// 各 agent 的 MCP 連線設定。指令格式要和 docs/usage.md 一致。
import type { ConnectInfo } from './api'

export const KEY_PLACEHOLDER = '<你的 API key>'

export interface ConnectStep { text: string; code?: string }
export interface AgentGuide { id: string; name: string; steps: ConnectStep[] }

const json = (v: unknown): string => JSON.stringify(v, null, 2)
const quote = (s: string): string => (/^[\w./:=\\-]+$/.test(s) ? s : `"${s}"`)

export function agentGuides(info: ConnectInfo, key: string = KEY_PLACEHOLDER): AgentGuide[] {
  const env: Record<string, string> = { FILEATLAS_API_KEY: key }
  if (info.config) env.FILEATLAS_CONFIG = info.config
  const pairs = Object.entries(env).map(([k, v]) => quote(`${k}=${v}`))
  const flags = (flag: string): string => pairs.map((p) => `${flag} ${p}`).join(' ')
  const run = [info.command, ...info.args].map(quote).join(' ')
  const terminal = info.windows ? '開啟 PowerShell，貼上並執行：' : '開啟終端機，貼上並執行：'
  const server = { command: info.command, args: info.args, env }

  return [
    {
      id: 'claude-desktop', name: 'Claude Desktop', steps: [
        { text: '在 Claude Desktop 開啟「設定」→「開發人員」→「編輯設定」，用文字編輯器打開 claude_desktop_config.json。' },
        { text: '檔案是空的就貼上整段；已經有 mcpServers 時，只把 "fileatlas" 那一段加進去。', code: json({ mcpServers: { fileatlas: server } }) },
        { text: '存檔後完全結束 Claude Desktop（包含系統匣圖示），再重新開啟。' },
      ],
    },
    {
      id: 'claude-code', name: 'Claude Code', steps: [
        { text: terminal, code: `claude mcp add fileatlas ${flags('-e')} -s user -- ${run}` },
        { text: '重新開啟 Claude Code，輸入 /mcp 確認 fileatlas 已連線。' },
      ],
    },
    {
      id: 'codex', name: 'Codex', steps: [
        { text: terminal, code: `codex mcp add fileatlas ${flags('--env')} -- ${run}` },
        { text: '重新開啟 Codex，輸入 /mcp 確認看得到 fileatlas。' },
      ],
    },
    {
      id: 'agy', name: 'agy', steps: [
        { text: terminal, code: `agy mcp add ${flags('--env')} fileatlas -- ${run}` },
        { text: '重新開啟 agy 後就能使用。' },
      ],
    },
    {
      id: 'opencode', name: 'opencode', steps: [
        { text: '用文字編輯器打開使用者資料夾裡的 .config/opencode/opencode.jsonc（或 opencode.json）。' },
        {
          text: '檔案是空的就貼上整段；已經有 mcp 時，只把 "fileatlas" 那一段加進去。',
          code: json({ mcp: { fileatlas: { type: 'local', command: [info.command, ...info.args], environment: env, enabled: true } } }),
        },
        { text: '存檔後重新開啟 opencode。' },
      ],
    },
    {
      id: 'other', name: '其他', steps: [
        { text: '支援 MCP 的程式大多可以用下面的設定（stdio），由 agent 自行啟動 FileAtlas：', code: json(server) },
        { text: '只支援網址連線（HTTP）的程式，填入這個網址；FileAtlas 服務要在執行中：', code: info.url },
        { text: '並加上這個 HTTP 標頭：', code: `Authorization: Bearer ${key}` },
      ],
    },
  ]
}
