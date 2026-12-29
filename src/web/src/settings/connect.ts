// 各 agent 的 MCP 連線設定。指令格式要和 docs/usage.md 一致。
import { t } from '@/i18n'
import type { ConnectInfo } from './api'

/** 只能由它自行啟動 FileAtlas（stdio）的 agent */
export const STDIO_ONLY = 'claude-desktop'
/** 指令裡只放這個字，不放真正的 key：指令會留在歷史紀錄，執行時同一台電腦的其他帳號也可能看到（Linux、macOS）。
 *  使用者再到 agent 的設定檔換成 key。 */
export const PASTE_KEY = 'PASTE_KEY_HERE'
export const keyPlaceholder = (): string => `<${t('app.connect.keyPlaceholder')}>`

export interface ConnectStep { text: string; code?: string }
export interface AgentGuide { id: string; name: string; steps: ConnectStep[] }
/** http＝連到執行中的 FileAtlas 服務；stdio＝由 agent 自行啟動 FileAtlas */
export type ConnectMode = 'http' | 'stdio'

const json = (v: unknown): string => JSON.stringify(v, null, 2)
const quote = (s: string): string => (/^[\w./:=\\-]+$/.test(s) ? s : `"${s}"`)

export function agentGuides(info: ConnectInfo, key: string = keyPlaceholder(), mode: ConnectMode = 'http'): AgentGuide[] {
  const env: Record<string, string> = { FILEATLAS_API_KEY: key }
  if (info.config) env.FILEATLAS_CONFIG = info.config
  const pairs = Object.entries({ ...env, FILEATLAS_API_KEY: PASTE_KEY }).map(([k, v]) => quote(`${k}=${v}`))
  const flags = (flag: string): string => pairs.map((p) => `${flag} ${p}`).join(' ')
  const run = [info.command, ...info.args].map(quote).join(' ')
  const terminal = t(info.windows ? 'app.connect.powershell' : 'app.connect.terminal')
  const server = { command: info.command, args: info.args, env }
  const http = mode === 'http'
  const bearer = `Bearer ${key}`
  const header = `"Authorization: Bearer ${PASTE_KEY}"`
  const pasteKey = (file: string): ConnectStep => ({ text: t('app.connect.pasteKey', { file, word: PASTE_KEY }), code: key })

  return [
    {
      id: 'claude-code', name: 'Claude Code', steps: [
        {
          text: terminal,
          code: http
            ? `claude mcp add --transport http fileatlas ${info.url} -s user --header ${header}`
            : `claude mcp add fileatlas ${flags('-e')} -s user -- ${run}`,
        },
        pasteKey('.claude.json'),
        { text: t('app.connect.removeOld'), code: 'claude mcp remove fileatlas -s user' },
        { text: t('app.connect.claudeCodeDone') },
      ],
    },
    {
      id: 'codex', name: 'Codex', steps: [
        { text: t('app.connect.codexOpen') },
        {
          text: t('app.connect.codexPaste'),
          code: http
            ? `[mcp_servers.fileatlas]\nurl = "${info.url}"\nhttp_headers = { Authorization = "${bearer}" }`
            : `[mcp_servers.fileatlas]\ncommand = ${JSON.stringify(info.command)}\nargs = ${JSON.stringify(info.args)}\n`
              + `env = { ${Object.entries(env).map(([k, v]) => `${k} = ${JSON.stringify(v)}`).join(', ')} }`,
        },
        { text: t('app.connect.codexDone') },
      ],
    },
    {
      id: 'agy', name: 'agy', steps: [
        { text: terminal, code: http ? `agy mcp add --header ${header} fileatlas ${info.url}` : `agy mcp add ${flags('--env')} fileatlas -- ${run}` },
        pasteKey('.gemini/config/mcp_config.json'),
        { text: t('app.connect.agyDone') },
      ],
    },
    {
      id: 'opencode', name: 'opencode', steps: [
        { text: t('app.connect.opencodeOpen') },
        {
          text: t('app.connect.opencodePaste'),
          code: json({
            mcp: {
              fileatlas: http
                ? { type: 'remote', url: info.url, headers: { Authorization: bearer }, enabled: true }
                : { type: 'local', command: [info.command, ...info.args], environment: env, enabled: true },
            },
          }),
        },
        { text: t('app.connect.opencodeDone') },
      ],
    },
    {
      id: STDIO_ONLY, name: 'Claude Desktop', steps: [
        { text: t('app.connect.desktopOpen') },
        { text: t('app.connect.desktopPaste'), code: json({ mcpServers: { fileatlas: server } }) },
        { text: t('app.connect.desktopDone') },
      ],
    },
    {
      id: 'other', name: t('app.connect.other'), steps: http
        ? [
            { text: t('app.connect.otherHttp'), code: info.url },
            { text: t('app.connect.otherHeader'), code: `Authorization: ${bearer}` },
          ]
        : [{ text: t('app.connect.otherStdio'), code: json(server) }],
    },
  ]
}

/** skill 內容依介面語言放在語言檔旁邊；讀不到要讓畫面顯示錯誤。 */
export async function fetchSkill(lang: string): Promise<string> {
  const path = `locales/${lang}/skill.md`
  const res = await fetch(path)
  if (!res.ok) throw new Error(`HTTP ${res.status}: ${path}`)
  return res.text()
}

/** 選用的 skill：讓 agent 遇到檔案問題時優先用 FileAtlas。只列出確認過位置的 agent。 */
export function skillSteps(id: string, windows: boolean, content: string): ConnectStep[] | null {
  const dir = { 'claude-code': '.claude', codex: '.codex' }[id]
  if (!dir) return null
  const path = `${dir}/skills/fileatlas`
  return [
    windows
      ? { text: t('app.connect.skillWindows'),
          code: `New-Item -ItemType Directory -Force "$HOME/${path}" | Out-Null; notepad "$HOME/${path}/SKILL.md"` }
      : { text: t('app.connect.skillUnix', { path }), code: `mkdir -p ~/${path}` },
    { text: t('app.connect.skillPaste'), code: content },
  ]
}
