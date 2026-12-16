# ProcureFlash (VouchFlow) — Grand Finale Demo Video Script
## Duration: 3 minutes | Moss Inference Hackathon — Long-Horizon Agents Track

---

## VIDEO OVERVIEW
- **Length:** 3 minutes (180 seconds)
- **Format:** Screen recording + voiceover narration
- **Resolution:** 1920x1080 (desktop app) + terminal overlay
- **Audio:** Clear narration, background music optional
- **Output:** MP4, H.264, 30fps

---

## SCENE BREAKDOWN

### SCENE 1: Hook (0:00–0:10) — "The Problem"
**Visual:** Split screen — Left: Person drowning in PDFs, Right: Slow RAG spinner (5s per query)
**Narration:** 
> "Enterprise procurement teams spend hours manually auditing vendor quotes against scattered policy PDFs. Standard RAG agents take 2-5 seconds per lookup. That's too slow for real negotiation."

**Text Overlay:** ❌ 2-5s per query | ❌ No memory | ❌ Manual actions

---

### SCENE 2: Solution Reveal (0:10–0:20) — "Enter ProcureFlash"
**Visual:** Logo animation → Architecture diagram (4 layers) → Moss logo
**Narration:**
> "ProcureFlash — VouchFlow. An autonomous procurement auditor powered by Moss Inference. Four layers: Colocated retrieval under 10ms, multi-tier inference under 200ms, persistent memory across negotiations, and autonomous action layer."

**Text Overlay:** ✅ <10ms retrieval | ✅ <200ms TTFT | ✅ Persistent memory | ✅ Autonomous actions

---

### SCENE 3: Live Demo — Upload (0:20–0:35)
**Visual:** Tauri desktop app — Drag & drop "acme_quote_Q1_2027.pdf"
**Narration:**
> "Let's see it live. I upload a vendor quote from Acme Industrial with three hidden policy violations."

**Visual:** File upload progress → Extraction results appear
**Narration:**
> "Tier 1 SLM extracts structured data in 42ms: 12 line items, 4 clauses, $9,450 total."

---

### SCENE 4: Live Demo — Verdicts Streaming (0:35–0:55)
**Visual:** Verdict cards streaming in real-time (token-by-token)
**Narration:**
> "Tier 2 fastlane-1 streams compliance verdicts with citations. Three violations detected: Net-45 payment terms exceeds Net-30 policy, 8% price variance exceeds 5% limit, and ISO 9001 certification missing."

**Visual:** Click to expand verdict → Shows policy citation (POL-PAY-001) + history citation (HIST-ACME-001)
**Narration:**
> "Each verdict includes policy citations and vendor history citations. Notice the Net-45 violation cites the historical exception Acme received last quarter."

---

### SCENE 5: Live Demo — Memory Hit (0:55–1:10)
**Visual:** "⚡ MEMORY HIT" banner appears — "Acme granted 3% volume discount Q4 2026"
**Narration:**
> "Here's the game-changer: Persistent memory. The system recalls Acme granted a 3% discount last quarter and suggests matching it. This cross-session clause memory works across multi-day negotiations."

**Visual:** Clause memory panel showing historical concessions
**Narration:**
> "Every clause pattern per vendor is tracked — verdicts, concessions, exceptions. The system learns from every negotiation."

---

### SCENE 6: Live Demo — Strategy & Actions (1:10–1:40)
**Visual:** Tier 3 strategy generated → Counter-offer terms displayed
**Narration:**
> "Tier 3 generates negotiation strategy: collaborative approach, counter-offer with Net-30 terms, 3% discount, ISO cert by delivery. Concessions acceptable, walk-away conditions defined."

**Visual:** Email sent notification → Slack approval card posted to #procurement-approvals
**Narration:**
> "Autonomous action layer: Counter-offer email sent to vendor. Interactive approval card posted to Slack with one-click buttons."

**Visual:** Click "Approve" on Slack card → Browser opens mock Ariba portal → PO auto-filled → Submit → Confirmation
**Narration:**
> "Manager clicks Approve. Browser agent auto-fills and submits the PO in the vendor portal. Confirmation captured."

---

### SCENE 7: Live Demo — Audit Trail (1:40–2:00)
**Visual:** Export button clicked → JSONL and PDF generated → Open PDF
**Narration:**
> "Complete audit trail exported: Every action, every latency, every citation. JSONL for machines, PDF for compliance officers. All 4 stages under 170ms total."

**Visual:** PDF scroll showing timeline, verdicts, citations, latency table
**Narration:**
> "Immutable log. Version diffs. Latency metrics per round. Ready for audit."

---

### SCENE 8: Stress Test Results (2:00–2:20)
**Visual:** Terminal running `python stress_test.py` → Results table
**Narration:**
> "But does it scale? 100 concurrent negotiations, 300 rounds. 100% success rate. P99 latency 27 milliseconds. 54 runs per second. All targets met."

**Visual:** Benchmarks table with green checkmarks
**Text Overlay:** 
- ✅ Extraction: 0.5ms (target 45ms)
- ✅ Retrieval: 2.5ms (target 10ms) 
- ✅ Verdict: 87ms (target 90ms)
- ✅ Total E2E: 17ms (target 170ms)
- ✅ Stress: 100% success, 54 runs/sec

---

### SCENE 9: Tech Stack & Moss Integration (2:20–2:40)
**Visual:** Architecture diagram with Moss integration points highlighted
**Narration:**
> "Built on Moss Inference: Colocated retrieval and inference for zero-copy performance. SLM for extraction, fastlane-1 for reasoning, all running locally — no cloud GPU, no data leaves your machine."

**Visual:** GitHub repo, CLI commands, desktop app
**Narration:**
> "Open source. Three commands to run. Tauri desktop app for demo. Python CLI for automation. MIT licensed."

---

### SCENE 10: Closing (2:40–3:00)
**Visual:** Logo + tagline + key metrics
**Narration:**
> "ProcureFlash — VouchFlow. Sub-200ms. Persistent memory. Autonomous action. Built with Moss Inference for the Long-Horizon Agents track. Thank you."

**Visual:** 
```
ProcureFlash (VouchFlow)
Sub-200ms TTFT  |  <10ms Retrieval  |  Persistent Memory  |  Autonomous Actions

github.com/steel3301/ProcureFlash
Moss Inference Hackathon — Long-Horizon Agents Track
```

**End screen:** Moss logo + Hackathon branding

---

## RECORDING CHECKLIST

### Pre-recording
- [ ] Clean desktop (only ProcureFlash windows visible)
- [ ] Terminal at `~/procureflash` with `procureflash serve` running
- [ ] Tauri app built and ready (`npm run tauri dev` or built binary)
- [ ] Mock Ariba portal running on localhost:3000
- [ ] Slack webhook/test workspace configured
- [ ] MailHog SMTP running on localhost:1025
- [ ] Whisper model cached (base)
- [ ] Screen recording software configured (OBS/Windows Game Bar)
- [ ] Microphone tested, noise-free

### Recording Tips
- [ ] Record at 1080p, 30fps minimum
- [ ] Use 2x speed for terminal output (speed up in post)
- [ ] Zoom in on key UI elements (verdict cards, citations)
- [ ] Keep mouse movements smooth and deliberate
- [ ] Pause 1 second between major actions
- [ ] Record narration separately for cleaner audio

### Post-production
- [ ] Trim to exactly 3:00
- [ ] Add text overlays for key metrics
- [ ] Add subtle transitions between scenes
- [ ] Normalize audio levels
- [ ] Add background music (low volume, corporate/tech)
- [ ] Export MP4 H.264, 1080p, 30fps
- [ ] Create thumbnail: Logo + "Sub-200ms | Persistent Memory | Autonomous Actions"

---

## BACKUP PLAN (If Live Demo Fails)
1. **Pre-recorded video** of full demo (this script)
2. **Static screenshots** of each step in slide deck
3. **Terminal output** from `python demo_scenario.py` as proof
4. **Stress test results** as separate terminal recording

---

## TIMING BUDGET
| Scene | Duration | Cumulative |
|-------|----------|------------|
| Hook | 10s | 0:10 |
| Solution | 10s | 0:20 |
| Upload | 15s | 0:35 |
| Verdicts | 20s | 0:55 |
| Memory | 15s | 1:10 |
| Strategy/Actions | 30s | 1:40 |
| Audit | 20s | 2:00 |
| Stress Test | 20s | 2:20 |
| Tech Stack | 20s | 2:40 |
| Closing | 20s | 3:00 |
| **Total** | **180s** | **3:00** |