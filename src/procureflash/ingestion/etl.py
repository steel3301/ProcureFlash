"""ETL pipelines for data sources."""
from __future__ import annotations

import csv
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Iterator

import pdfplumber
import structlog
from tqdm import tqdm

from procureflash.config import get_settings
from procureflash.moss_client import get_moss_client
from procureflash.retrieval.qdrant_client import get_qdrant_client

logger = structlog.get_logger(__name__)


# ===========================================
# Base Classes
# ===========================================

class Clause:
    """Normalized clause representation."""

    def __init__(
        self,
        id: str,
        text: str,
        category: str,
        source_doc: str,
        metadata: dict[str, Any] | None = None,
    ):
        self.id = id
        self.text = text
        self.category = category
        self.source_doc = source_doc
        self.metadata = metadata or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "metadata": {
                "category": self.category,
                "source_doc": self.source_doc,
                **self.metadata,
            },
        }

    def content_hash(self) -> str:
        """Hash of clause text for deduplication."""
        return hashlib.sha256(self.text.encode()).hexdigest()[:16]


class VendorRecord:
    """Normalized vendor history record."""

    def __init__(
        self,
        id: str,
        vendor_id: str,
        vendor_name: str,
        record_type: str,  # discount, exception, sla_breach, negotiation
        content: str,
        metadata: dict[str, Any] | None = None,
    ):
        self.id = id
        self.vendor_id = vendor_id
        self.vendor_name = vendor_name
        self.record_type = record_type
        self.content = content
        self.metadata = metadata or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.content,
            "metadata": {
                "vendor_id": self.vendor_id,
                "vendor_name": self.vendor_name,
                "record_type": self.record_type,
                **self.metadata,
            },
        }


class BaseETL:
    """Base ETL class with common functionality."""

    def __init__(self):
        self.settings = get_settings()
        self.moss = None
        self.qdrant = None

    async def initialize(self):
        """Initialize clients."""
        self.moss = await get_moss_client()
        self.qdrant = await get_qdrant_client()

    async def embed_and_index(
        self,
        collection: str,
        items: list[Clause | VendorRecord],
        batch_size: int = 32,
    ) -> int:
        """Embed items and index in Qdrant."""
        if not items:
            return 0

        # Handle both Clause (has .text) and VendorRecord (has .content)
        texts = []
        for item in items:
            if hasattr(item, 'text'):
                texts.append(item.text)
            elif hasattr(item, 'content'):
                texts.append(item.content)
            else:
                texts.append(str(item))

        embeddings = await self.moss.embed_texts(texts)

        # Prepare for Qdrant
        ids = [item.id for item in items]
        metadatas = [item.metadata for item in items]

        return await self.qdrant.upsert_batch(
            collection=collection,
            ids=ids,
            texts=texts,
            embeddings=embeddings,
            metadatas=metadatas,
        )


# ===========================================
# Kaggle Procurement KPI CSV
# ===========================================

class KaggleETL(BaseETL):
    """ETL for Kaggle Procurement KPI CSV (~700 PO records)."""

    def __init__(self, csv_path: str):
        super().__init__()
        self.csv_path = Path(csv_path)

    def extract(self) -> Iterator[VendorRecord]:
        """Extract vendor history records from CSV."""
        if not self.csv_path.exists():
            logger.warning("kaggle_csv_not_found", path=str(self.csv_path))
            return

        with open(self.csv_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                vendor_id = row.get("Vendor_ID", "unknown")
                vendor_name = row.get("Vendor_Name", "Unknown Vendor")

                # Create records for different aspects
                # 1. Price variance record
                if "Price_Variance_Pct" in row:
                    yield VendorRecord(
                        id=f"kaggle_price_{vendor_id}_{row.get('PO_Number', 'unknown')}",
                        vendor_id=vendor_id,
                        vendor_name=vendor_name,
                        record_type="price_variance",
                        content=f"PO {row.get('PO_Number')}: {row.get('Item_Description')} "
                                f"at ${row.get('Unit_Price')} (variance: {row.get('Price_Variance_Pct')}%)",
                        metadata={
                            "po_number": row.get("PO_Number"),
                            "item": row.get("Item_Description"),
                            "unit_price": row.get("Unit_Price"),
                            "variance_pct": row.get("Price_Variance_Pct"),
                            "date": row.get("PO_Date"),
                            "source": "kaggle",
                        },
                    )

                # 2. Delivery performance
                if "Delivery_Days" in row:
                    yield VendorRecord(
                        id=f"kaggle_delivery_{vendor_id}_{row.get('PO_Number', 'unknown')}",
                        vendor_id=vendor_id,
                        vendor_name=vendor_name,
                        record_type="delivery_performance",
                        content=f"PO {row.get('PO_Number')}: Delivered in {row.get('Delivery_Days')} days "
                                f"(promised: {row.get('Promised_Days')} days)",
                        metadata={
                            "po_number": row.get("PO_Number"),
                            "actual_days": row.get("Delivery_Days"),
                            "promised_days": row.get("Promised_Days"),
                            "date": row.get("PO_Date"),
                            "source": "kaggle",
                        },
                    )

    async def run(self) -> int:
        """Run full ETL pipeline."""
        await self.initialize()

        records = list(self.extract())
        logger.info("kaggle_extracted", count=len(records))

        if records:
            count = await self.embed_and_index("vendor_history", records)
            logger.info("kaggle_indexed", count=count)
            return count
        return 0


# ===========================================
# CUAD Contracts
# ===========================================

class CuadETL(BaseETL):
    """ETL for CUAD (500+ contracts, 41 clause categories)."""

    CUAD_CATEGORIES = [
        "Anti-Assignment", "Audit Rights", "Bankruptcy", "Cap On Liability",
        "Change Of Control", "Confidentiality", "Covenant Not To Sue",
        "Effective Date", "Exclusivity", "Governing Law", "Indemnification",
        "Insurance", "Ip Ownership", "License Grant", "Limitation Of Liability",
        "Liquidated Damages", "Most Favored Nation", "Non-Compete",
        "Non-Solicitation", "Notice", "Payment Terms", "Permitted Use",
        "Publicity", "Renewal Term", "Revenue Share", "Right Of First Refusal",
        "Security Requirements", "Term For Convenience", "Termination For Cause",
        "Third Party Beneficiary", "Warranty", "Assignment", "Audit",
        "Bankruptcy Clause", "Change Control", "Confidential Information",
        "Data Protection", "Dispute Resolution", "Force Majeure",
        "Intellectual Property", "Liability Cap",
    ]

    def __init__(self, cuad_dir: str):
        super().__init__()
        self.cuad_dir = Path(cuad_dir)

    def extract(self) -> Iterator[Clause]:
        """Extract clauses from CUAD JSON files."""
        if not self.cuad_dir.exists():
            logger.warning("cuad_dir_not_found", path=str(self.cuad_dir))
            return

        for json_file in self.cuad_dir.glob("*.json"):
            with open(json_file, "r", encoding="utf-8") as f:
                data = json.load(f)

            contract_name = data.get("contract_name", json_file.stem)

            for clause_data in data.get("clauses", []):
                category = clause_data.get("category", "Unknown")
                text = clause_data.get("text", "").strip()

                if not text or len(text) < 50:
                    continue

                clause_id = f"cuad_{json_file.stem}_{clause_data.get('clause_id', 'unknown')}"
                yield Clause(
                    id=clause_id,
                    text=text,
                    category=category,
                    source_doc=contract_name,
                    metadata={
                        "cuad_category": category,
                        "contract_name": contract_name,
                        "clause_type": clause_data.get("type", ""),
                        "source": "cuad",
                    },
                )

    async def run(self) -> int:
        """Run full ETL pipeline."""
        await self.initialize()

        clauses = list(self.extract())
        logger.info("cuad_extracted", count=len(clauses))

        if clauses:
            count = await self.embed_and_index("contracts", clauses)
            logger.info("cuad_indexed", count=count)
            return count
        return 0


# ===========================================
# ERPNext/IDURAR Demo Data
# ===========================================

class ErpnextETL(BaseETL):
    """ETL for ERPNext/IDURAR demo data (vendors, RFQs, POs, price lists)."""

    def __init__(self, api_url: str = "", api_key: str = "", api_secret: str = ""):
        super().__init__()
        self.api_url = api_url
        self.api_key = api_key
        self.api_secret = api_secret
        self._use_mock = not api_url

    def extract_vendors(self) -> Iterator[Clause]:
        """Extract vendor policies as clauses."""
        if self._use_mock:
            # Mock vendor policy data
            mock_policies = [
                ("VEND-001", "Acme Industrial", "payment_terms", "Net 30 payment terms required for all POs"),
                ("VEND-001", "Acme Industrial", "price_variance", "Maximum 5% price variance from contracted rates"),
                ("VEND-001", "Acme Industrial", "iso_certification", "ISO 9001 certification mandatory"),
                ("VEND-002", "Beta Supplies", "payment_terms", "Net 45 payment terms"),
                ("VEND-002", "Beta Supplies", "price_variance", "Maximum 3% price variance"),
                ("VEND-003", "Gamma Corp", "payment_terms", "Net 60 payment terms"),
                ("VEND-003", "Gamma Corp", "sla", "99.5% on-time delivery SLA"),
            ]
            for vendor_id, vendor_name, category, text in mock_policies:
                yield Clause(
                    id=f"erpnext_policy_{vendor_id}_{category}",
                    text=text,
                    category=category,
                    source_doc=f"{vendor_name} Vendor Agreement",
                    metadata={
                        "vendor_id": vendor_id,
                        "vendor_name": vendor_name,
                        "policy_type": category,
                        "source": "erpnext",
                    },
                )
        else:
            # TODO: Implement actual ERPNext API calls
            pass

    def extract_vendor_history(self) -> Iterator[VendorRecord]:
        """Extract vendor history records."""
        if self._use_mock:
            mock_history = [
                ("VEND-001", "Acme Industrial", "discount",
                 "Granted 3% volume discount Q4 2026 for orders >$50k",
                 {"quarter": "Q4 2026", "discount_pct": 3, "min_order": 50000}),
                ("VEND-001", "Acme Industrial", "sla_breach",
                 "SLA breach October 2026: 3 late deliveries in 2 weeks",
                 {"date": "2026-10-15", "breach_type": "late_delivery", "count": 3}),
                ("VEND-001", "Acme Industrial", "exception",
                 "Exception granted for Net-45 terms on PO-2026-045",
                 {"po_number": "PO-2026-045", "terms": "Net-45", "approved_by": "Procurement Manager"}),
                ("VEND-002", "Beta Supplies", "discount",
                 "Standard 2% early payment discount (Net-10)",
                 {"discount_pct": 2, "terms": "Net-10"}),
            ]
            for vendor_id, vendor_name, rtype, content, meta in mock_history:
                yield VendorRecord(
                    id=f"erpnext_hist_{vendor_id}_{rtype}_{hash(content) % 10000}",
                    vendor_id=vendor_id,
                    vendor_name=vendor_name,
                    record_type=rtype,
                    content=content,
                    metadata={**meta, "source": "erpnext"},
                )
        else:
            # TODO: Implement actual ERPNext API calls
            pass

    async def run(self) -> tuple[int, int]:
        """Run full ETL pipeline."""
        await self.initialize()

        policies = list(self.extract_vendors())
        history = list(self.extract_vendor_history())

        logger.info("erpnext_extracted", policies=len(policies), history=len(history))

        policy_count = await self.embed_and_index("policies", policies) if policies else 0
        history_count = await self.embed_and_index("vendor_history", history) if history else 0

        logger.info("erpnext_indexed", policies=policy_count, history=history_count)
        return policy_count, history_count


# ===========================================
# OpenProcurement/OCDS JSON
# ===========================================

class OpenProcurementETL(BaseETL):
    """ETL for OpenProcurement/OCDS JSON datasets."""

    def __init__(self, data_dir: str):
        super().__init__()
        self.data_dir = Path(data_dir)

    def extract_tenders(self) -> Iterator[Clause]:
        """Extract policy-relevant clauses from tenders."""
        if not self.data_dir.exists():
            logger.warning("openprocurement_dir_not_found", path=str(self.data_dir))
            return

        for json_file in self.data_dir.glob("*.json"):
            with open(json_file, "r", encoding="utf-8") as f:
                data = json.load(f)

            # OCDS format: extract tender requirements as policy clauses
            tender = data.get("tender", {})
            tender_id = tender.get("id", json_file.stem)

            # Extract requirements
            for req in tender.get("requirements", []):
                text = req.get("description", "").strip()
                if len(text) > 50:
                    yield Clause(
                        id=f"ocds_req_{tender_id}_{req.get('id', 'unknown')}",
                        text=text,
                        category="requirement",
                        source_doc=f"Tender {tender_id}",
                        metadata={
                            "tender_id": tender_id,
                            "requirement_id": req.get("id"),
                            "source": "openprocurement",
                        },
                    )

            # Extract award criteria as policies
            for criterion in tender.get("awardCriteria", []):
                text = criterion.get("description", "").strip()
                if len(text) > 50:
                    yield Clause(
                        id=f"ocds_criterion_{tender_id}_{criterion.get('id', 'unknown')}",
                        text=text,
                        category="award_criterion",
                        source_doc=f"Tender {tender_id}",
                        metadata={
                            "tender_id": tender_id,
                            "criterion_id": criterion.get("id"),
                            "source": "openprocurement",
                        },
                    )

    def extract_contracts(self) -> Iterator[Clause]:
        """Extract clauses from awarded contracts."""
        if not self.data_dir.exists():
            return

        for json_file in self.data_dir.glob("*.json"):
            with open(json_file, "r", encoding="utf-8") as f:
                data = json.load(f)

            contracts = data.get("contracts", [])
            for contract in contracts:
                contract_id = contract.get("id", "unknown")
                for clause in contract.get("clauses", []):
                    text = clause.get("text", "").strip()
                    if len(text) > 50:
                        yield Clause(
                            id=f"ocds_contract_{contract_id}_{clause.get('id', 'unknown')}",
                            text=text,
                            category=clause.get("type", "contract_clause"),
                            source_doc=f"Contract {contract_id}",
                            metadata={
                                "contract_id": contract_id,
                                "clause_type": clause.get("type"),
                                "source": "openprocurement",
                            },
                        )

    async def run(self) -> tuple[int, int]:
        """Run full ETL pipeline."""
        await self.initialize()

        tenders = list(self.extract_tenders())
        contracts = list(self.extract_contracts())

        logger.info("openprocurement_extracted", tenders=len(tenders), contracts=len(contracts))

        tender_count = await self.embed_and_index("policies", tenders) if tenders else 0
        contract_count = await self.embed_and_index("contracts", contracts) if contracts else 0

        logger.info("openprocurement_indexed", tenders=tender_count, contracts=contract_count)
        return tender_count, contract_count


# ===========================================
# Main ETL Runner
# ===========================================

async def run_all_etl(
    kaggle_csv: str = "",
    cuad_dir: str = "",
    erpnext_url: str = "",
    openprocurement_dir: str = "",
) -> dict[str, int]:
    """Run all ETL pipelines."""
    results = {}

    # Kaggle
    if kaggle_csv and Path(kaggle_csv).exists():
        etl = KaggleETL(kaggle_csv)
        results["kaggle_vendor_history"] = await etl.run()
    else:
        logger.info("kaggle_skipped", reason="file not found")

    # CUAD
    if cuad_dir and Path(cuad_dir).exists():
        etl = CuadETL(cuad_dir)
        results["cuad_contracts"] = await etl.run()
    else:
        logger.info("cuad_skipped", reason="dir not found")

    # ERPNext
    etl = ErpnextETL(erpnext_url)
    policy_count, history_count = await etl.run()
    results["erpnext_policies"] = policy_count
    results["erpnext_vendor_history"] = history_count

    # OpenProcurement
    if openprocurement_dir and Path(openprocurement_dir).exists():
        etl = OpenProcurementETL(openprocurement_dir)
        tender_count, contract_count = await etl.run()
        results["openprocurement_tenders"] = tender_count
        results["openprocurement_contracts"] = contract_count
    else:
        logger.info("openprocurement_skipped", reason="dir not found")

    return results


if __name__ == "__main__":
    import asyncio

    async def main():
        results = await run_all_etl(
            kaggle_csv="./data/kaggle_procurement_kpi.csv",
            cuad_dir="./data/cuad",
            openprocurement_dir="./data/openprocurement",
        )
        print("ETL Results:", results)

    asyncio.run(main())