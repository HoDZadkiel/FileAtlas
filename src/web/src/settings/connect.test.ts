// 使用者會原封不動貼上這些設定：路徑有空格、設定檔不在預設位置時也要能用。
import { expect, it } from 'vitest'
import { agentGuides, KEY_PLACEHOLDER } from './connect'

const info = { command: 'C:\\Program Files\\FileAtlas\\fileatlas.exe', args: ['mcp'], config: null as string | null, url: 'http://127.0.0.1:8790/mcp', windows: true }
const code = (id: string, i = info, key?: string) => agentGuides(i, key).find((a) => a.id === id)!.steps.flatMap((s) => s.code ?? [])

it('有空格的路徑在指令中加引號，在 JSON 中正確跳脫', () => {
  expect(code('claude-code')[0]).toContain('-- "C:\\Program Files\\FileAtlas\\fileatlas.exe" mcp')
  expect(JSON.parse(code('claude-desktop')[0]!).mcpServers.fileatlas.command).toBe(info.command)
  expect(JSON.parse(code('opencode')[0]!).mcp.fileatlas.command).toEqual([info.command, 'mcp'])
})

it('每個 agent 都帶入 key；沒有 key 時用看得出來要替換的文字', () => {
  for (const g of agentGuides(info, 'fa_test')) expect(g.steps.map((s) => s.code).join()).toContain('fa_test')
  for (const g of agentGuides(info)) expect(g.steps.map((s) => s.code).join()).toContain(KEY_PLACEHOLDER)
})

it('設定檔不在預設位置時要指定，否則 agent 會讀到另一份索引', () => {
  const custom = { ...info, config: 'D:\\my data\\fileatlas.yaml' }
  for (const id of ['claude-code', 'codex', 'agy']) expect(code(id, custom)[0]).toContain('"FILEATLAS_CONFIG=D:\\my data\\fileatlas.yaml"')
  expect(JSON.parse(code('claude-desktop', custom)[0]!).mcpServers.fileatlas.env.FILEATLAS_CONFIG).toBe(custom.config)
  expect(code('claude-desktop')[0]).not.toContain('FILEATLAS_CONFIG')
})

it('網址連線使用目前設定的埠', () => {
  expect(code('other')).toContain('http://127.0.0.1:8790/mcp')
})
