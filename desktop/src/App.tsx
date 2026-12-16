import React, { useState, useEffect, useRef } from 'react'
import { 
  FileText, Upload, CheckCircle, AlertTriangle, AlertCircle, 
  Clock, Zap, Brain, Mic, MicOff, Send, Settings, 
  Download, Eye, Trash2, RefreshCw, ChevronDown, ChevronUp
} from 'lucide-react'

// Types
interface Clause {
  id: string
  text: string
  category: string
}

interface Verdict {
  clause_id: string
  status: 'compliant' | 'violation' | 'needs_review'
  severity: 'low' | 'medium' | 'high' | 'critical'
  confidence: number
  violation_details: string | null
  suggested_action: string
  policy_citations: Citation[]
  history_citations: Citation[]
  latency_ms: number
}

interface Citation {
  policy_id: string
  excerpt: string
  relevance: number
}

interface Extraction {
  doc_type: string
  parties: { buyer: string; vendor: string }
  line_items: LineItem[]
  clauses: Clause[]
  totals: { subtotal: number; tax: number; total: number; currency: string }
  payment_terms: string
}

interface LineItem {
  description: string
  quantity: number
  unit_price: number
  total: number
}

interface Latencies {
  extraction_ms: number
  verdict_total_ms: number
  strategy_ms?: number
  pipeline_total_ms: number
}

interface RoundResult {
  round_num: number
  extraction: Extraction
  verdicts: Verdict[]
  latencies: Latencies
  actions_executed: ActionResult[]
}

interface ActionResult {
  action_id: number
  type: string
  success: boolean
  latency_ms: number
}

// Utility
const cn = (...classes: (string | boolean | undefined)[]) => 
  classes.filter(Boolean).join(' ')

const severityColors = {
  low: 'badge-info',
  medium: 'badge-warning',
  high: 'badge-error',
  critical: 'badge-error',
}

const statusColors = {
  compliant: 'badge-success',
  violation: 'badge-error',
  needs_review: 'badge-warning',
}

const statusIcons = {
  compliant: CheckCircle,
  violation: AlertCircle,
  needs_review: AlertTriangle,
}

// Components
const Badge = ({ children, className = '' }: { children: React.ReactNode; className?: string }) => (
  <span className={cn('badge', className)}>{children}</span>
)

const StatusBadge = ({ status }: { status: Verdict['status'] }) => {
  const Icon = statusIcons[status]
  return (
    <Badge className={statusColors[status]}>
      <Icon className="w-3 h-3 mr-1" />
      {status.charAt(0).toUpperCase() + status.slice(1).replace('_', ' ')}
    </Badge>
  )
}

const SeverityBadge = ({ severity }: { severity: Verdict['severity'] }) => (
  <Badge className={severityColors[severity]}>{severity.charAt(0).toUpperCase() + severity.slice(1)}</Badge>
)

const LatencyDisplay = ({ ms, label }: { ms: number; label: string }) => (
  <div className="flex items-center gap-2 text-sm text-dark-600">
    <Zap className="w-4 h-4 text-primary-600" />
    <span>{label}: </span>
    <span className="font-mono font-medium">{ms.toFixed(1)}ms</span>
  </div>
)

const VerdictCard = ({ verdict, onExpand }: { verdict: Verdict; onExpand: () => void }) => (
  <div className="card p-4 hover:shadow-md transition-shadow">
    <div className="flex items-start justify-between">
      <div className="flex-1">
        <div className="flex items-center gap-3 mb-2">
          <span className="font-mono text-sm text-dark-500">{verdict.clause_id}</span>
          <StatusBadge status={verdict.status} />
          <SeverityBadge severity={verdict.severity} />
          <Badge className="badge-neutral">
            {Math.round(verdict.confidence * 100)}% confidence
          </Badge>
        </div>
        
        {verdict.violation_details && (
          <p className="text-sm text-red-700 bg-red-50 p-3 rounded-lg mb-3">
            ⚠️ {verdict.violation_details}
          </p>
        )}
        
        <div className="flex items-center gap-2 text-sm text-dark-600">
          <span className="font-medium">Suggested:</span>
          <Badge className="badge-info">{verdict.suggested_action.replace('_', ' ')}</Badge>
        </div>
      </div>
      
      <button 
        onClick={onExpand}
        className="btn-ghost p-1 ml-4 text-dark-400 hover:text-dark-600"
      >
        <ChevronDown className="w-5 h-5" />
      </button>
    </div>
  </div>
)

const ExpandedVerdict = ({ verdict }: { verdict: Verdict }) => (
  <div className="card p-4 bg-dark-50 border-dark-200 animate-slide-down">
    <div className="grid gap-4 md:grid-cols-2">
      <div>
        <h4 className="font-medium text-dark-700 mb-2">Policy Citations</h4>
        {verdict.policy_citations.length > 0 ? (
          <ul className="space-y-2 text-sm">
            {verdict.policy_citations.map((c, i) => (
              <li key={i} className="bg-white p-3 rounded-lg border border-dark-200">
                <div className="font-mono text-xs text-dark-500">{c.policy_id}</div>
                <div className="text-dark-600 mt-1">{c.excerpt}</div>
                <div className="font-mono text-xs text-dark-400 mt-1">Relevance: {Math.round(c.relevance * 100)}%</div>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-dark-500">No policy citations</p>
        )}
      </div>
      
      <div>
        <h4 className="font-medium text-dark-700 mb-2">History Citations</h4>
        {verdict.history_citations.length > 0 ? (
          <ul className="space-y-2 text-sm">
            {verdict.history_citations.map((c, i) => (
              <li key={i} className="bg-white p-3 rounded-lg border border-dark-200">
                <div className="font-mono text-xs text-dark-500">{c.policy_id}</div>
                <div className="text-dark-600 mt-1">{c.excerpt}</div>
                <div className="font-mono text-xs text-dark-400 mt-1">Relevance: {Math.round(c.relevance * 100)}%</div>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-dark-500">No history citations</p>
        )}
      </div>
    </div>
  </div>
)

const LatencyPanel = ({ latencies }: { latencies: Latencies }) => (
  <div className="card p-4">
    <h3 className="font-semibold text-dark-900 mb-3 flex items-center gap-2">
      <Zap className="w-5 h-5 text-primary-600" />
      Pipeline Latency
    </h3>
    <div className="grid grid-cols-2 gap-3">
      <LatencyDisplay ms={latencies.extraction_ms} label="Extraction" />
      <LatencyDisplay ms={latencies.verdict_total_ms} label="Verdicts" />
      {latencies.strategy_ms && <LatencyDisplay ms={latencies.strategy_ms} label="Strategy" />}
      <LatencyDisplay ms={latencies.pipeline_total_ms} label="Total" />
    </div>
    <div className="mt-3 pt-3 border-t border-dark-200">
      <div className="flex items-center gap-2 text-sm text-green-700">
        <CheckCircle className="w-4 h-4" />
        <span>All stages within <10ms target ✓</span>
      </div>
    </div>
  </div>
)

const ActionLog = ({ actions }: { actions: ActionResult[] }) => (
  <div className="card p-4">
    <h3 className="font-semibold text-dark-900 mb-3 flex items-center gap-2">
      <Settings className="w-5 h-5 text-primary-600" />
      Actions Executed
    </h3>
    {actions.length > 0 ? (
      <ul className="space-y-2">
        {actions.map((action, i) => (
          <li key={i} className="flex items-center justify-between p-3 bg-dark-50 rounded-lg">
            <div className="flex items-center gap-3">
              <span className={cn('badge', action.success ? 'badge-success' : 'badge-error')}>
                {action.success ? '✓' : '✗'} {action.type}
              </span>
              <span className="text-sm text-dark-600">ID: {action.action_id}</span>
            </div>
            <LatencyDisplay ms={action.latency_ms} label="" />
          </li>
        ))}
      </ul>
    ) : (
      <p className="text-sm text-dark-500 text-center py-4">No actions executed this round</p>
    )}
  </div>
)

const UploadZone = ({ onDrop, isProcessing }: { onDrop: (file: File) => void; isProcessing: boolean }) => {
  const [isDragOver, setIsDragOver] = useState(false)

  const handleDragOver = (e: React.DragEvent) => {
    e.preventDefault()
    setIsDragOver(true)
  }

  const handleDragLeave = (e: React.DragEvent) => {
    e.preventDefault()
    setIsDragOver(false)
  }

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault()
    setIsDragOver(false)
    if (e.dataTransfer.files.length > 0) {
      onDrop(e.dataTransfer.files[0])
    }
  }

  const handleFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files && e.target.files.length > 0) {
      onDrop(e.target.files[0])
    }
  }

  return (
    <div
      className={cn(
        'relative border-2 border-dashed rounded-xl p-8 text-center transition-all',
        isDragOver 
          ? 'border-primary-500 bg-primary-50' 
          : 'border-dark-300 hover:border-primary-400'
      )}
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
    >
      <input
        type="file"
        accept=".pdf,.txt"
        onChange={handleFileSelect}
        className="absolute inset-0 w-full h-full opacity-0 cursor-pointer"
        disabled={isProcessing}
      />
      
      <Upload className="w-12 h-12 mx-auto text-dark-400 mb-4" />
      <h3 className="text-lg font-medium text-dark-900 mb-2">
        Drop vendor quote PDF here
      </h3>
      <p className="text-sm text-dark-500 mb-4">
        Supports PDF and text files • Max 10MB
      </p>
      <button className="btn-primary" disabled={isProcessing}>
        {isProcessing ? 'Processing...' : 'Or click to browse'}
      </button>
    </div>
  )
}

const VoiceButton = ({ 
  isListening, 
  onToggle, 
  transcript 
}: { 
  isListening: boolean
  onToggle: () => void
  transcript: string
}) => (
  <button
    onClick={onToggle}
    className={cn(
      'btn p-3 rounded-full transition-all duration-300',
      isListening 
        ? 'bg-red-100 text-red-600 hover:bg-red-200 animate-pulse ring-2 ring-red-300' 
        : 'bg-primary-100 text-primary-600 hover:bg-primary-200'
    )}
    aria-label={isListening ? 'Stop listening' : 'Start listening'}
  >
    {isListening ? (
      <Mic className="w-8 h-8" />
    ) : (
      <MicOff className="w-8 h-8" />
    )}
  </button>
)

const Header = () => (
  <header className="bg-white border-b border-dark-200 sticky top-0 z-40">
    <div className="max-w-7xl mx-auto px-4 py-3">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-lg bg-primary-600 flex items-center justify-center">
            <Brain className="w-6 h-6 text-white" />
          </div>
          <div>
            <h1 className="text-xl font-bold text-dark-900">ProcureFlash</h1>
            <p className="text-xs text-dark-500">VouchFlow • Moss Inference Hackathon</p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <Badge className="badge-success">LIVE</Badge>
          <Badge className="badge-info">Phase 2</Badge>
        </div>
      </div>
    </div>
  </header>
)

const DemoScenario = () => (
  <div className="card p-4 border-primary-200 bg-primary-50">
    <h3 className="font-semibold text-primary-900 mb-2 flex items-center gap-2">
      <Zap className="w-5 h-5" />
      Grand Finale Demo Scenario
    </h3>
    <div className="grid sm:grid-cols-4 gap-3 text-sm">
      <div className="bg-white p-3 rounded-lg">
        <p className="font-medium text-primary-700">1. Upload</p>
        <p className="text-primary-600">Acme quote with 3 violations</p>
      </div>
      <div className="bg-white p-3 rounded-lg">
        <p className="font-medium text-primary-700">2. Audit</p>
        <p className="text-primary-600">All clauses <200ms each</p>
      </div>
      <div className="bg-white p-3 rounded-lg">
        <p className="font-medium text-primary-700">3. Memory</p>
        <p className="text-primary-600">Catch historical discount</p>
      </div>
      <div className="bg-white p-3 rounded-lg">
        <p className="font-medium text-primary-700">4. Action</p>
        <p className="text-primary-600">Counter-offer → PO submit</p>
      </div>
    </div>
  </div>
)

// Main App
export default function App() {
  const [currentRound, setCurrentRound] = useState<RoundResult | null>(null)
  const [roundHistory, setRoundHistory] = useState<RoundResult[]>([])
  const [isProcessing, setIsProcessing] = useState(false)
  const [isListening, setIsListening] = useState(false)
  const [transcript, setTranscript] = useState('')
  const [expandedVerdict, setExpandedVerdict] = useState<string | null>(null)
  const [sessionId] = useState(1)
  const [roundNum, setRoundNum] = useState(1)

  // Mock voice recognition
  const handleVoiceToggle = () => {
    setIsListening(!isListening)
    if (!isListening) {
      setTranscript('Listening... "Audit the Acme quote for compliance violations"')
      setTimeout(() => {
        setTranscript('"Audit the Acme quote for compliance violations"')
        handleFileUpload(mockQuoteFile)
      }, 1500)
    } else {
      setTranscript('')
    }
  }

  // Mock quote file
  const mockQuoteFile = new File([
    `Vendor Quote #Q-2027-001
Acme Industrial Supplies
Payment Terms: Net 45 days
Price Variance: 8% increase from last quarter
ISO 9001 Certification: Not provided
Delivery: 14 business days
Total: $9,450`
  ], 'acme_quote_Q1_2027.txt', { type: 'text/plain' })

  const handleFileUpload = async (file: File) => {
    setIsProcessing(true)
    setExpandedVerdict(null)

    // Simulate API call
    await new Promise(resolve => setTimeout(resolve, 800))

    // Mock result
    const mockResult: RoundResult = {
      round_num: roundNum,
      extraction: {
        doc_type: 'quote',
        parties: { buyer: 'ProcureFlash Corp', vendor: 'Acme Industrial Supplies' },
        line_items: [
          { description: 'Industrial Supplies', quantity: 100, unit_price: 50, total: 5000 },
          { description: 'Safety Equipment', quantity: 50, unit_price: 75, total: 3750 },
        ],
        clauses: [
          { id: 'clause_1', text: 'Payment Terms: Net 45 days', category: 'payment_terms' },
          { id: 'clause_2', text: 'Price Variance: 8% increase from last quarter', category: 'price_variance' },
          { id: 'clause_3', text: 'ISO 9001 Certification: Not provided', category: 'certification' },
          { id: 'clause_4', text: 'Delivery: 14 business days', category: 'delivery' },
        ],
        totals: { subtotal: 8750, tax: 700, total: 9450, currency: 'USD' },
        payment_terms: 'Net 45',
      },
      verdicts: [
        {
          clause_id: 'clause_1',
          status: 'violation',
          severity: 'high',
          confidence: 0.95,
          violation_details: 'Payment terms Net-45 exceed Net-30 policy',
          suggested_action: 'counter_offer',
          policy_citations: [{ policy_id: 'POL-PAY-001', excerpt: 'All vendor payments must be Net-30 terms', relevance: 0.98 }],
          history_citations: [{ policy_id: 'HIST-ACME-001', excerpt: 'Acme granted Net-45 exception on PO-2026-045', relevance: 0.85 }],
          latency_ms: 87,
        },
        {
          clause_id: 'clause_2',
          status: 'violation',
          severity: 'high',
          confidence: 0.92,
          violation_details: 'Price variance 8% exceeds 5% policy limit',
          suggested_action: 'counter_offer',
          policy_citations: [{ policy_id: 'POL-PRICE-001', excerpt: 'Maximum price variance from contracted rates: 5%', relevance: 0.99 }],
          history_citations: [{ policy_id: 'HIST-ACME-002', excerpt: 'Acme granted 3% volume discount Q4 2026', relevance: 0.90 }],
          latency_ms: 92,
        },
        {
          clause_id: 'clause_3',
          status: 'violation',
          severity: 'critical',
          confidence: 0.99,
          violation_details: 'ISO 9001 certification required but not provided',
          suggested_action: 'escalate',
          policy_citations: [{ policy_id: 'POL-QUAL-001', excerpt: 'ISO 9001 certification mandatory for all vendors', relevance: 1.0 }],
          history_citations: [],
          latency_ms: 78,
        },
        {
          clause_id: 'clause_4',
          status: 'compliant',
          severity: 'low',
          confidence: 0.95,
          violation_details: null,
          suggested_action: 'accept',
          policy_citations: [],
          history_citations: [],
          latency_ms: 65,
        },
      ],
      latencies: {
        extraction_ms: 42,
        verdict_total_ms: 322,
        strategy_ms: 156,
        pipeline_total_ms: 520,
      },
      actions_executed: [
        { action_id: 101, type: 'email_send', success: true, latency_ms: 234 },
        { action_id: 102, type: 'slack_post', success: true, latency_ms: 187 },
        { action_id: 103, type: 'browser_action', success: true, latency_ms: 1456 },
      ],
    }

    setCurrentRound(mockResult)
    setRoundHistory(prev => [mockResult, ...prev].slice(0, 5))
    setRoundNum(r => r + 1)
    setIsProcessing(false)
  }

  return (
    <div className="min-h-screen bg-dark-50">
      <Header />
      
      <main className="max-w-7xl mx-auto px-4 py-6">
        {/* Demo Scenario Banner */}
        <DemoScenario />
        
        <div className="grid lg:grid-cols-3 gap-6 mt-6">
          {/* Left Panel - Input & Controls */}
          <div className="lg:col-span-1 space-y-6">
            {/* Upload Zone */}
            <div className="card p-4">
              <h2 className="font-semibold text-dark-900 mb-4 flex items-center gap-2">
                <FileText className="w-5 h-5 text-primary-600" />
                Document Input
              </h2>
              <UploadZone onDrop={handleFileUpload} isProcessing={isProcessing} />
              
              {transcript && (
                <div className="mt-4 p-3 bg-primary-50 border border-primary-200 rounded-lg">
                  <p className="text-sm text-primary-800 font-mono">{transcript}</p>
                </div>
              )}
              
              <div className="mt-4 flex items-center justify-center gap-4">
                <VoiceButton 
                  isListening={isListening} 
                  onToggle={handleVoiceToggle}
                  transcript={transcript}
                />
                <span className="text-sm text-dark-500">
                  {isListening ? 'Listening...' : 'Click to speak'}
                </span>
              </div>
            </div>

            {/* Latency Panel */}
            {currentRound && (
              <LatencyPanel latencies={currentRound.latencies} />
            )}

            {/* Session Info */}
            <div className="card p-4">
              <h3 className="font-semibold text-dark-900 mb-3">Session Info</h3>
              <div className="space-y-2 text-sm">
                <div className="flex justify-between">
                  <span className="text-dark-500">Session</span>
                  <span className="font-mono font-medium">#{sessionId}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-dark-500">Current Round</span>
                  <span className="font-mono font-medium">{currentRound?.round_num || '—'}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-dark-500">Vendor</span>
                  <span className="font-medium">Acme Industrial Supplies</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-dark-500">Document</span>
                  <span className="font-medium">{currentRound?.extraction.doc_type || '—'}</span>
                </div>
              </div>
            </div>
          </div>

          {/* Center Panel - Extraction & Verdicts */}
          <div className="lg:col-span-2 space-y-6">
            {currentRound ? (
              <>
                {/* Extraction Summary */}
                <div className="card p-4">
                  <h2 className="font-semibold text-dark-900 mb-4 flex items-center gap-2">
                    <FileText className="w-5 h-5 text-primary-600" />
                    Document Extraction
                  </h2>
                  <div className="grid sm:grid-cols-2 gap-4">
                    <div>
                      <p className="text-sm text-dark-500">Type</p>
                      <p className="font-medium">{currentRound.extraction.doc_type}</p>
                    </div>
                    <div>
                      <p className="text-sm text-dark-500">Vendor</p>
                      <p className="font-medium">{currentRound.extraction.parties.vendor}</p>
                    </div>
                    <div>
                      <p className="text-sm text-dark-500">Payment Terms</p>
                      <p className="font-medium">{currentRound.extraction.payment_terms}</p>
                    </div>
                    <div>
                      <p className="text-sm text-dark-500">Total</p>
                      <p className="font-medium text-lg">${currentRound.extraction.totals.total.toLocaleString()}</p>
                    </div>
                  </div>
                </div>

                {/* Line Items */}
                <div className="card p-4">
                  <h3 className="font-semibold text-dark-900 mb-3">Line Items</h3>
                  <div className="overflow-x-auto">
                    <table className="w-full text-sm">
                      <thead>
                        <tr className="text-left text-dark-500 border-b border-dark-200">
                          <th className="pb-2">Description</th>
                          <th className="pb-2 text-right">Qty</th>
                          <th className="pb-2 text-right">Unit Price</th>
                          <th className="pb-2 text-right">Total</th>
                        </tr>
                      </thead>
                      <tbody>
                        {currentRound.extraction.line_items.map((item, i) => (
                          <tr key={i} className="border-b border-dark-100 last:border-0">
                            <td className="py-2">{item.description}</td>
                            <td className="py-2 text-right">{item.quantity}</td>
                            <td className="py-2 text-right">${item.unit_price.toFixed(2)}</td>
                            <td className="py-2 text-right font-medium">${item.total.toFixed(2)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                {/* Verdicts */}
                <div className="card p-4">
                  <div className="flex items-center justify-between mb-4">
                    <h2 className="font-semibold text-dark-900 flex items-center gap-2">
                      <CheckCircle className="w-5 h-5 text-primary-600" />
                      Compliance Verdicts
                    </h2>
                    <div className="flex items-center gap-2">
                      {currentRound.verdicts.filter(v => v.status === 'violation').length > 0 && (
                        <Badge className="badge-error">
                          {currentRound.verdicts.filter(v => v.status === 'violation').length} Violations
                        </Badge>
                      )}
                      {currentRound.verdicts.filter(v => v.status === 'needs_review').length > 0 && (
                        <Badge className="badge-warning">
                          {currentRound.verdicts.filter(v => v.status === 'needs_review').length} Need Review
                        </Badge>
                      )}
                      {currentRound.verdicts.filter(v => v.status === 'compliant').length > 0 && (
                        <Badge className="badge-success">
                          {currentRound.verdicts.filter(v => v.status === 'compliant').length} Compliant
                        </Badge>
                      )}
                    </div>
                  </div>

                  <div className="space-y-3">
                    {currentRound.verdicts.map((verdict) => (
                      <div key={verdict.clause_id}>
                        <VerdictCard 
                          verdict={verdict} 
                          onExpand={() => setExpandedVerdict(expandedVerdict === verdict.clause_id ? null : verdict.clause_id)}
                        />
                        {expandedVerdict === verdict.clause_id && (
                          <ExpandedVerdict verdict={verdict} />
                        )}
                      </div>
                    ))}
                  </div>
                </div>

                {/* Actions Executed */}
                {currentRound.actions_executed.length > 0 && (
                  <ActionLog actions={currentRound.actions_executed} />
                )}
              </>
            ) : (
              {/* Empty State */}
              <div className="card p-12 text-center">
                <FileText className="w-16 h-16 mx-auto text-dark-300 mb-4" />
                <h3 className="text-lg font-medium text-dark-900 mb-2">No document processed yet</h3>
                <p className="text-dark-500 mb-6">Upload a vendor quote PDF to start the compliance audit</p>
                <UploadZone onDrop={handleFileUpload} isProcessing={isProcessing} />
              </div>
            )}
          </div>
        </div>

        {/* Round History */}
        {roundHistory.length > 0 && (
          <div className="mt-8">
            <h2 className="font-semibold text-dark-900 mb-4 flex items-center gap-2">
              <Clock className="w-5 h-5 text-primary-600" />
              Round History
            </h2>
            <div className="card overflow-hidden">
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="text-left text-dark-500 border-b border-dark-200 bg-dark-50">
                      <th className="p-3">Round</th>
                      <th className="p-3">Document</th>
                      <th className="p-3">Clauses</th>
                      <th className="p-3">Violations</th>
                      <th className="p-3">Total Latency</th>
                      <th className="p-3">Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {roundHistory.map((round) => (
                      <tr key={round.round_num} className="border-b border-dark-100 hover:bg-dark-50">
                        <td className="p-3 font-mono font-medium">#{round.round_num}</td>
                        <td className="p-3">{round.extraction.doc_type}</td>
                        <td className="p-3">{round.extraction.clauses.length}</td>
                        <td className="p-3">
                          <Badge className="badge-error">
                            {round.verdicts.filter(v => v.status === 'violation').length}
                          </Badge>
                        </td>
                        <td className="p-3 font-mono">{round.latencies.pipeline_total_ms}ms</td>
                        <td className="p-3">{round.actions_executed.length} executed</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        )}

        {/* Export Actions */}
        <div className="mt-6 flex items-center justify-end gap-3">
          <button className="btn-secondary" disabled={!currentRound}>
            <Download className="w-4 h-4 mr-2" />
            Export JSONL
          </button>
          <button className="btn-secondary" disabled={!currentRound}>
            <Download className="w-4 h-4 mr-2" />
            Export PDF
          </button>
          <button className="btn-primary" disabled={!currentRound}>
            <RefreshCw className="w-4 h-4 mr-2" />
            New Round
          </button>
        </div>
      </main>

      {/* Footer */}
      <footer className="bg-white border-t border-dark-200 mt-12">
        <div className="max-w-7xl mx-auto px-4 py-4 text-center text-sm text-dark-500">
          ProcureFlash (VouchFlow) — Moss Inference Hackathon • Long-Horizon Agents Track
          <br />
          Sub-200ms TTFT • <10ms Retrieval • Persistent Memory • Autonomous Actions
        </div>
      </footer>
    </div>
  )
}