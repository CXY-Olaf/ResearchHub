export type Obj = Record<string, any>
export type Tag = { id: string; name: string; aliases?: string[]; definition?: string; parent?: string }
export type Taxonomy = { version?: string; domain: Tag[]; task: Tag[]; method: Tag[] }
export type Work = Obj & { id: string; title: string; tags?: Record<string, string[]> }
export type Job = Obj & { id: string; status: string; stage: string; report_date: string }
export type Report = Obj & { report_date: string; revision_id: string; items?: Work[] }
export type HubStatus = Obj & { today: string; active_job?: Job | null; latest_report?: Report | null }
