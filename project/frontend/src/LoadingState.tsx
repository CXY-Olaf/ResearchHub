import type { ReactNode } from 'react'

export default function LoadingState({ children }: { children: ReactNode }) {
  return <div className="loading" role="status" aria-live="polite"><span className="loading-indicator" aria-hidden="true" /><span>{children}</span></div>
}
