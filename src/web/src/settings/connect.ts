// 各 agent 的 MCP 連線設定。指令格式要和 docs/usage.md 一致。
import type { ConnectInfo } from './api'
import SKILL from './fileatlas-skill.md?raw'

/** 只能由它自行啟動 FileAtlas（stdio）的 agent */
export const STDIO_ONLY = 'claude-desktop'
export const KEY_PLACEHOLDER = '<你的 API key>'

export interface ConnectStep { text: string; code?: string }
export interface AgentGuide { id: string; name: string; steps: ConnectStep[] }
/** http＝連到執行中的 FileAtlas 服務；stdio＝由 agent 自行啟動 FileAtlas */
export type ConnectMode = 'http' | 'stdio'

const json = (v: unknown): string => JSON.stringify(v, null, 2)
const quote = (s: string): string => (/^[\w./:=\\-]+$/.test(s) ? s : `"${s}"`)

export function agentGuides(info: ConnectInfo, key: string = KEY_PLACEHOLDER, mode: ConnectMode = 'http'): AgentGuide[] {
  const env: Record<string, string> = { FILEATLAS_API_KEY: key }
  if (info.config) env.FILEATLAS_CONFIG = info.config
  const pairs = Object.entries(env).map(([k, v]) => quote(`${k}=${v}`))
  const flags = (flag: string): string => pairs.map((p) => `${flag} ${p}`).join(' ')
  const run = [info.command, ...info.args].map(quote).join(' ')
  const terminal = info.windows ? '開啟 PowerShell，貼上並執行：' : '開啟終端機，貼上並執行：'
  const server = { command: info.command, args: info.args, env }
  const http = mode === 'http'
  const bearer = `Bearer ${key}`
  const header = `"Authorization: ${bearer}"`

  return [
    {
      id: 'claude-code', name: 'Claude Code', steps: [
        {
          text: terminal,
          code: http
            ? `claude mcp add --transport http fileatlas ${info.url} -s user --header ${header}`
            : `claude mcp add fileatlas ${flags('-e')} -s user -- ${run}`,
        },
        { text: '顯示已經有 fileatlas 時，先執行這一行移除舊的設定，再執行上一步：', code: 'claude mcp remove fileatlas -s user' },
        { text: '重新開啟 Claude Code，輸入 /mcp 確認 fileatlas 已連線。' },
      ],
    },
    {
      id: 'codex', name: 'Codex', steps: [
        ...(http
          ? [
              { text: '用文字編輯器打開使用者資料夾裡的 .codex/config.toml，沒有就建立一個。' },
              {
                text: '在檔案最後貼上這一段；已經有 [mcp_servers.fileatlas] 時，用這一段取代舊的。',
                code: `[mcp_servers.fileatlas]\nurl = "${info.url}"\nhttp_headers = { Authorization = "${bearer}" }`,
              },
            ]
          : [{ text: terminal, code: `codex mcp add fileatlas ${flags('--env')} -- ${run}` }]),
        { text: '重新開啟 Codex，輸入 /mcp 確認看得到 fileatlas。' },
      ],
    },
    {
      id: 'agy', name: 'agy', steps: [
        { text: terminal, code: http ? `agy mcp add --header ${header} fileatlas ${info.url}` : `agy mcp add ${flags('--env')} fileatlas -- ${run}` },
        { text: '重新開啟 agy 後就能使用。' },
      ],
    },
    {
      id: 'opencode', name: 'opencode', steps: [
        { text: '用文字編輯器打開使用者資料夾裡的 .config/opencode/opencode.jsonc（或 opencode.json）。' },
        {
          text: '檔案是空的就貼上整段；已經有 mcp 時，只把 "fileatlas" 那一段加進去。',
          code: json({
            mcp: {
              fileatlas: http
                ? { type: 'remote', url: info.url, headers: { Authorization: bearer }, enabled: true }
                : { type: 'local', command: [info.command, ...info.args], environment: env, enabled: true },
            },
          }),
        },
        { text: '存檔後重新開啟 opencode。' },
      ],
    },
    {
      id: STDIO_ONLY, name: 'Claude Desktop', steps: [
        { text: '在 Claude Desktop 開啟「設定」→「開發人員」→「編輯設定」，用文字編輯器打開 claude_desktop_config.json。' },
        { text: '檔案是空的就貼上整段；已經有 mcpServers 時，只把 "fileatlas" 那一段加進去。', code: json({ mcpServers: { fileatlas: server } }) },
        { text: '存檔後完全結束 Claude Desktop（包含系統匣圖示），再重新開啟。' },
      ],
    },
    {
      id: 'other', name: '其他', steps: http
        ? [
            { text: '在 agent 的 MCP 設定選擇 HTTP（streamable HTTP），填入這個網址：', code: info.url },
            { text: '並加上這個 HTTP 標頭：', code: `Authorization: ${bearer}` },
          ]
        : [{ text: '支援 MCP 的程式大多可以用下面的設定（stdio），由 agent 自行啟動 FileAtlas：', code: json(server) }],
    },
  ]
}

/** 選用的 skill：讓 agent 遇到檔案問題時優先用 FileAtlas。只列出確認過位置的 agent。 */
export function skillSteps(id: string, windows: boolean): ConnectStep[] | null {
  const dir = { 'claude-code': '.claude', codex: '.codex' }[id]
  if (!dir) return null
  const path = `${dir}/skills/fileatlas`
  return [
    windows
      ? { text: '開啟 PowerShell，貼上並執行，會開啟一個空白檔案（詢問是否建立時選「是」）：',
          code: `New-Item -ItemType Directory -Force "$HOME/${path}" | Out-Null; notepad "$HOME/${path}/SKILL.md"` }
      : { text: `執行下面的指令，再用文字編輯器建立 ~/${path}/SKILL.md：`, code: `mkdir -p ~/${path}` },
    { text: '貼上下面的內容並存檔，再重新開啟 agent：', code: SKILL },
  ]
}
