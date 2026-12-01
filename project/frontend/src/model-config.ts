export type ModelMode = 'auto' | 'disabled' | 'codex_cli' | 'openai_compatible'
export type ModelConfig = { mode: ModelMode; base_url: string; model: string; has_key: boolean; status: Record<string, any>; key_accessible?: boolean; config_error?: string }
export type ModelDraft = { mode: ModelMode; base_url: string; model: string; api_key: string; clear_key: boolean }

export const modeNames: Record<ModelMode, string> = {
  auto: '自动选择',
  disabled: '仅资料汇报',
  codex_cli: '本机 Codex CLI',
  openai_compatible: 'OpenAI 兼容接口',
}

export function draftFromConfig(config: ModelConfig): ModelDraft {
  return { mode: config.mode || 'auto', base_url: config.base_url || '', model: config.model || '', api_key: '', clear_key: false }
}

export function modelConfigPayload(draft: ModelDraft) {
  return {
    mode: draft.mode,
    base_url: draft.base_url.trim(),
    model: draft.model.trim(),
    ...(draft.clear_key ? { clear_key: true } : draft.api_key.trim() ? { api_key: draft.api_key.trim() } : {}),
  }
}
