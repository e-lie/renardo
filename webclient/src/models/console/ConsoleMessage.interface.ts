export type ConsoleMessageLevel = 'info' | 'warning' | 'error' | 'debug' | 'command' | 'success' | 'warn'

export interface ConsoleMessageInterface {
  id: string
  message: string
  level: ConsoleMessageLevel
  timestamp?: Date | string
  source?: string
  metadata?: Record<string, any>
}
