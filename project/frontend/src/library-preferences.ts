const key = 'research-hub.page-size'
export function readPageSize() { try { const value = Number(localStorage.getItem(key)); return [20, 50, 100].includes(value) ? value : 20 } catch { return 20 } }
export function savePageSize(value: number) { if ([20, 50, 100].includes(value)) { try { localStorage.setItem(key, String(value)) } catch { /* Current page still applies the choice. */ } } }
