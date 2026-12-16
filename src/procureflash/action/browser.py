"""Browser automation tool for vendor portal interactions."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Optional

import structlog

from procureflash.config import get_settings, ActionConfig

logger = structlog.get_logger(__name__)


@dataclass
class BrowserResult:
    """Result of browser action."""
    success: bool
    action: str
    data: dict[str, Any]
    latency_ms: float
    error: Optional[str] = None
    screenshot_path: Optional[str] = None


class BrowserTool:
    """
    Browser automation using Playwright.
    Supports: PO submission, catalog scraping, portal navigation.
    """

    def __init__(self, config: ActionConfig | None = None):
        self.config = config or get_settings().action
        self._browser = None
        self._context = None
        self._page = None

    async def _get_page(self):
        """Lazy initialize browser and page."""
        if self._page is None:
            try:
                from playwright.async_api import async_playwright

                self._playwright = await async_playwright().start()
                self._browser = await self._playwright.chromium.launch(
                    headless=self.config.browser_headless,
                    channel=self.config.browser_channel,
                )
                self._context = await self._browser.new_context(
                    viewport={"width": 1280, "height": 720},
                )
                self._page = await self._context.new_page()
                self._page.set_default_timeout(self.config.browser_timeout)
            except ImportError:
                logger.warning("playwright not installed, using mock")
        return self._page

    async def submit_po(
        self,
        portal_url: str,
        po_data: dict[str, Any],
        credentials: dict[str, str] | None = None,
    ) -> BrowserResult:
        """
        Submit Purchase Order to vendor portal.

        Args:
            portal_url: Vendor portal URL
            po_data: PO data (vendor, items, totals, terms)
            credentials: Optional login credentials

        Returns:
            BrowserResult with submission status
        """
        start = time.perf_counter()

        page = await self._get_page()
        if page is None:
            return await self._mock_submit_po(portal_url, po_data, start)

        try:
            # Navigate to portal
            await page.goto(portal_url, wait_until="networkidle")

            # Login if credentials provided
            if credentials:
                await self._login(page, credentials)

            # Navigate to PO creation
            await self._navigate_to_po_creation(page)

            # Fill PO form
            await self._fill_po_form(page, po_data)

            # Submit
            await self._submit_form(page)

            # Capture confirmation
            confirmation = await self._capture_confirmation(page)

            latency = (time.perf_counter() - start) * 1000
            logger.info("po_submitted", portal=portal_url, po_number=po_data.get("po_number"), latency_ms=latency)

            return BrowserResult(
                success=True,
                action="po_submit",
                data={"confirmation": confirmation, "po_number": po_data.get("po_number")},
                latency_ms=latency,
            )

        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            logger.error("po_submit_failed", portal=portal_url, latency_ms=latency, error=str(e))

            # Try to capture screenshot for debugging
            screenshot = None
            try:
                if page:
                    screenshot = f"./tmp/po_submit_error_{int(time.time())}.png"
                    await page.screenshot(path=screenshot)
            except Exception:
                pass

            return BrowserResult(
                success=False,
                action="po_submit",
                data={"po_number": po_data.get("po_number")},
                latency_ms=latency,
                error=str(e),
                screenshot_path=screenshot,
            )

    async def scrape_catalog(
        self,
        portal_url: str,
        category: str | None = None,
        credentials: dict[str, str] | None = None,
    ) -> BrowserResult:
        """Scrape vendor catalog from portal."""
        start = time.perf_counter()

        page = await self._get_page()
        if page is None:
            return await self._mock_scrape_catalog(portal_url, category, start)

        try:
            await page.goto(portal_url, wait_until="networkidle")

            if credentials:
                await self._login(page, credentials)

            # Navigate to catalog
            await page.click('a:has-text("Catalog"), a:has-text("Products")', timeout=5000)

            if category:
                await page.click(f'text="{category}"', timeout=3000)

            # Extract products
            products = await page.evaluate("""
                () => {
                    const items = document.querySelectorAll('.product-item, .catalog-item, tr.product');
                    return Array.from(items).map(item => ({
                        name: item.querySelector('.name, .product-name, td:nth-child(1)')?.innerText || '',
                        sku: item.querySelector('.sku, .product-sku, td:nth-child(2)')?.innerText || '',
                        price: item.querySelector('.price, .product-price, td:nth-child(3)')?.innerText || '',
                        description: item.querySelector('.desc, .description, td:nth-child(4)')?.innerText || '',
                    })).filter(p => p.name);
                }
            """)

            latency = (time.perf_counter() - start) * 1000
            return BrowserResult(
                success=True,
                action="catalog_scrape",
                data={"products": products, "count": len(products)},
                latency_ms=latency,
            )

        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            return BrowserResult(
                success=False,
                action="catalog_scrape",
                data={},
                latency_ms=latency,
                error=str(e),
            )

    async def check_portal_status(self, portal_url: str) -> BrowserResult:
        """Check if vendor portal is accessible."""
        start = time.perf_counter()

        page = await self._get_page()
        if page is None:
            latency = (time.perf_counter() - start) * 1000
            return BrowserResult(
                success=True,
                action="portal_check",
                data={"status": "mock_ok", "url": portal_url},
                latency_ms=latency,
            )

        try:
            response = await page.goto(portal_url, wait_until="domcontentloaded", timeout=10000)
            latency = (time.perf_counter() - start) * 1000

            return BrowserResult(
                success=response.ok if response else False,
                action="portal_check",
                data={"status": response.status if response else "unknown", "url": portal_url},
                latency_ms=latency,
            )
        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            return BrowserResult(
                success=False,
                action="portal_check",
                data={"url": portal_url},
                latency_ms=latency,
                error=str(e),
            )

    async def _login(self, page, credentials: dict[str, str]) -> None:
        """Login to portal (generic implementation)."""
        # Try common login selectors
        selectors = [
            'input[name="username"], input[name="email"], input[id="username"], input[id="email"]',
            'input[name="password"], input[id="password"]',
            'button[type="submit"], input[type="submit"], button:has-text("Login"), button:has-text("Sign In")',
        ]

        await page.fill(selectors[0], credentials.get("username", ""))
        await page.fill(selectors[1], credentials.get("password", ""))
        await page.click(selectors[2])
        await page.wait_for_load_state("networkidle")

    async def _navigate_to_po_creation(self, page) -> None:
        """Navigate to PO creation page."""
        # Try common navigation patterns
        nav_selectors = [
            'a:has-text("Create PO"), a:has-text("New PO"), a:has-text("Purchase Order")',
            'button:has-text("Create PO"), button:has-text("New Order")',
        ]
        for sel in nav_selectors:
            try:
                await page.click(sel, timeout=3000)
                await page.wait_for_load_state("networkidle")
                break
            except Exception:
                continue

    async def _fill_po_form(self, page, po_data: dict[str, Any]) -> None:
        """Fill PO form fields."""
        # Vendor selection
        vendor_selectors = [
            'select[name="vendor_id"], select[id="vendor"]',
            'input[name="vendor"], input[id="vendor_search"]',
        ]
        for sel in vendor_selectors:
            try:
                await page.fill(sel, po_data.get("vendor_name", ""))
                break
            except Exception:
                continue

        # Line items
        items = po_data.get("line_items", [])
        for i, item in enumerate(items):
            # This would need portal-specific implementation
            # Generic approach: try to find "Add Item" and fill
            try:
                await page.click('button:has-text("Add Item"), button:has-text("Add Line")', timeout=2000)
                await page.fill(f'input[name="items[{i}].description"]', item.get("description", ""))
                await page.fill(f'input[name="items[{i}].quantity"]', str(item.get("quantity", 1)))
                await page.fill(f'input[name="items[{i}].unit_price"]', str(item.get("unit_price", 0)))
            except Exception:
                continue

    async def _submit_form(self, page) -> None:
        """Submit the form."""
        submit_selectors = [
            'button[type="submit"]:has-text("Submit"), button:has-text("Submit PO")',
            'button:has-text("Create PO"), input[type="submit"][value*="Submit"]',
        ]
        for sel in submit_selectors:
            try:
                await page.click(sel, timeout=3000)
                await page.wait_for_load_state("networkidle")
                break
            except Exception:
                continue

    async def _capture_confirmation(self, page) -> dict[str, Any]:
        """Capture submission confirmation."""
        try:
            # Try to find confirmation number/text
            confirmation_text = await page.evaluate("""
                () => {
                    const el = document.querySelector('.confirmation, .success-message, .po-number, .order-number');
                    return el ? el.innerText : '';
                }
            """)
            return {"confirmation_text": confirmation_text, "url": page.url}
        except Exception:
            return {"url": page.url}

    # Mock implementations for development
    async def _mock_submit_po(self, portal_url: str, po_data: dict, start: float) -> BrowserResult:
        await asyncio.sleep(0.1)  # Simulate network
        latency = (time.perf_counter() - start) * 1000
        return BrowserResult(
            success=True,
            action="po_submit",
            data={"confirmation": f"MOCK_PO_{po_data.get('po_number', '001')}", "po_number": po_data.get("po_number")},
            latency_ms=latency,
        )

    async def _mock_scrape_catalog(self, portal_url: str, category: str | None, start: float) -> BrowserResult:
        await asyncio.sleep(0.05)
        latency = (time.perf_counter() - start) * 1000
        return BrowserResult(
            success=True,
            action="catalog_scrape",
            data={"products": [
                {"name": "Industrial Widget", "sku": "IW-001", "price": "$45.00"},
                {"name": "Safety Goggles", "sku": "SG-002", "price": "$12.50"},
            ], "count": 2},
            latency_ms=latency,
        )

    async def close(self) -> None:
        """Close browser."""
        if self._context:
            await self._context.close()
        if self._browser:
            await self._browser.close()
        if hasattr(self, '_playwright'):
            await self._playwright.stop()


# Global instance
_browser_tool: BrowserTool | None = None


def get_browser_tool() -> BrowserTool:
    """Get or create global browser tool."""
    global _browser_tool
    if _browser_tool is None:
        _browser_tool = BrowserTool()
    return _browser_tool


import asyncio