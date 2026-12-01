export async function api<T = any>(path: string, options?: RequestInit, timeoutMs = 18000): Promise<T> {
  const controller = new AbortController()
  const timeout = setTimeout(() => controller.abort(), timeoutMs)
  try {
    const response = await fetch(`/api${path}`, {
      ...options,
      headers: { 'Content-Type': 'application/json', ...options?.headers },
      signal: options?.signal || controller.signal,
    })
    if (!response.ok) {
      const body = await response.json().catch(() => ({}))
      const detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail || body.error || '')
      throw new Error(detail || `请求失败（HTTP ${response.status}）`)
    }
    if (response.status === 204) return undefined as T
    return response.json()
  } catch (error) {
    if (error instanceof TypeError) throw new Error('无法连接后端。请检查本地服务是否运行，页面会继续尝试连接。')
    if (error instanceof DOMException && error.name === 'AbortError') throw new Error('请求超时。后台任务会继续运行，可稍后刷新查看。')
    throw error
  } finally { clearTimeout(timeout) }
}
export const post = <T = any>(path: string, body: unknown = {}, timeoutMs = 18000) => api<T>(path, { method: 'POST', body: JSON.stringify(body) }, timeoutMs)
export const patch = <T = any>(path: string, body: unknown) => api<T>(path, { method: 'PATCH', body: JSON.stringify(body) })
export const put = <T = any>(path: string, body: unknown) => api<T>(path, { method: 'PUT', body: JSON.stringify(body) })
export const jobKey = () => crypto.randomUUID()
