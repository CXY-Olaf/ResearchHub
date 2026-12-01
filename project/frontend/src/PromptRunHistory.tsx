import { promptFeatureName } from './prompt-templates'
import type { Obj } from './types'
import { array, label } from './utils'

const runLabels: Record<string, string> = { completed: '已完成', success: '已完成', skipped: '已跳过', disabled: '未启用', failed: '失败', pending: '待处理', budget_deferred: '预算延后', deferred: '已延后', cached: '复用结果', cancelled: '已取消' }
export default function PromptRunHistory({ runs }: { runs?: Obj[] }) {
  const items = array<Obj>(runs)
  if (!items.length) return null
  return <details className="prompt-run-history"><summary>提示词执行记录 <span>{items.length} 项</span></summary><div className="table-wrap"><table><thead><tr><th>功能</th><th>实际状态</th><th>固定模板</th><th>调用数</th></tr></thead><tbody>{items.map((run, index) => <tr key={index}><td>{promptFeatureName(run.feature || '')}</td><td>{runLabels[run.status] || label(run.status)}{run.reason && <small>{run.reason}</small>}</td><td>{run.template?.name || run.template?.template_id || run.template?.id || '—'}{run.template?.version != null && <small>v{run.template.version}</small>}</td><td>{typeof run.model_calls_actual === 'number' ? run.model_calls_actual : '—'}</td></tr>)}</tbody></table></div></details>
}
