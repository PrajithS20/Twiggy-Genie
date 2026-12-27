import { useEffect, useState } from 'react'
import { api } from './api'

type Case = {
  id:number; request:string; city:string; success:boolean; reply:string
  errors:string[]; seconds:number; tools:number; mode:string[]; reason?:string
}
type Report = {
  source:string; passed:number; intents:number; violations:number; mean_tools:number
  mean_seconds:number; total_model_cost_usd:number; gemini_intents:number; fallback_intents:number
  retries:number|null; cases:Case[]; safety:{name:string; passed:boolean}[]
}

export function Evaluation({token}:{token:string}) {
  const [report,setReport] = useState<Report>()
  const [failed,setFailed] = useState(false)
  const [onlyMisses,setOnlyMisses] = useState(false)
  useEffect(()=>{
    api<Report>('evaluation',token).then(setReport).catch(()=>setFailed(true))
  },[token])
  if (!report) return <p>{failed ? 'Unable to load evaluation results.' : 'Loading results…'}</p>
  return <div className="evaluation">
    <p>Recorded run · {report.source}</p>
    <div className="metrics">
      <div><b>{report.passed}/{report.intents} · {Math.round(100*report.passed/report.intents)}%</b>Task success</div>
      <div><b>{report.violations}</b>Constraint violations</div>
      <div><b>{report.mean_seconds} s</b>Mean latency</div>
      <div><b>{report.mean_tools}</b>Mean tool calls</div>
      <div><b>US${report.total_model_cost_usd}</b>Estimated model cost</div>
      <div><b>{report.gemini_intents}/{report.intents}</b>Gemini requests</div>
    </div>
    <p>{report.fallback_intents} fallbacks in saved cases{report.retries != null && ' · '+report.retries+(report.retries === 1 ? ' retry' : ' retries')}</p>
    <details><summary>Safety tests · {report.safety.filter(s=>s.passed).length}/{report.safety.length} passed locally</summary>
      {report.safety.map(s=><p key={s.name}>{s.passed ? 'Passed' : 'Failed'} · {s.name}</p>)}
    </details>
    <label className="memory-toggle"><input type="checkbox" checked={onlyMisses} onChange={e=>setOnlyMisses(e.target.checked)}/> Show only missed cases</label>
    {report.cases.filter(c=>!onlyMisses || !c.success).map(c=><details key={c.id}>
      <summary className={c.success ? '' : 'miss'}>{c.id} · {c.success ? 'Passed' : 'Missed'} · {c.city} · {c.request}</summary>
      {c.reason && <p>{c.reason}</p>}
      <p>{c.reply}</p>
      {!!c.errors.length && <p>{c.errors.join(', ')}</p>}
      <small>{c.tools} calls · {c.seconds.toFixed(2)} s · {c.mode.join(', ')}</small>
    </details>)}
  </div>
}
