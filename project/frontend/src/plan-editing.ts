import type { Obj } from './types'
export function mergePlanRows(current: Obj[], incoming: Obj[]) { const result = new Map(current.map(row => [row.id, row])); incoming.forEach(row => result.set(row.id, row)); return [...result.values()] }
export const splitKeywords = (value: string) => value.split(/[,，\n]/).map(item => item.trim()).filter(Boolean)
