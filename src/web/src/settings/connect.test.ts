// 使用者會原封不動貼上這些設定：路徑有空格、設定檔不在預設位置時也要能用。
import { expect, it, vi } from 'vitest'
// @ts-expect-error 沒有安裝 Node 的型別；vitest 本身在 Node 上執行
import { readFileSync } from 'node:fs'
import { agentGuides, fetchSkill, keyPlaceholder, skillSteps, type ConnectMode } from './connect'

const SKILL = readFileSync('../fileatlas/locales/zh-Hant/skill.md', 'utf-8') // 與 vitest.setup.ts 一樣從 src/web 起算

const info = { command: 'C:\\Program Files\\FileAtlas\\fileatlas.exe', args: ['mcp'], config: null as string | null, url: 'http://127.0.0.1:8790/mcp', lan_urls: [] as string[], windows: true }
const code = (id: string, i = info, key?: string, mode: ConnectMode = 'stdio') => agentGuides(i, key, mode).find((a) => a.id === id)!.steps.flatMap((s) => s.code ?? [])

it('有空格的路徑在指令中加引號，在 JSON 中正確跳脫', () => {
  expect(code('claude-code')[0]).toContain('-- "C:\\Program Files\\FileAtlas\\fileatlas.exe" mcp')
  expect(JSON.parse(code('claude-desktop')[0]!).mcpServers.fileatlas.command).toBe(info.command)
  expect(JSON.parse(code('opencode')[0]!).mcp.fileatlas.command).toEqual([info.command, 'mcp'])
})

it('每個 agent 都帶入 key；沒有 key 時用看得出來要替換的文字', () => {
  for (const mode of ['http', 'stdio'] as const) {
    for (const g of agentGuides(info, 'fa_test', mode)) expect(g.steps.map((s) => s.code).join()).toContain('fa_test')
    for (const g of agentGuides(info, undefined, mode)) expect(g.steps.map((s) => s.code).join()).toContain(keyPlaceholder())
  }
})

it('key 不能出現在要執行的指令裡：指令會留在歷史紀錄，執行時其他帳號也可能看到', () => {
  for (const mode of ['http', 'stdio'] as const) {
    for (const id of ['claude-code', 'agy']) {
      const [command, key] = code(id, info, 'fa_test', mode)
      expect(command).toContain('PASTE_KEY_HERE')
      expect(command).not.toContain('fa_test')
      expect(key).toBe('fa_test') // 貼到設定檔的那一步
    }
    for (const g of agentGuides(info, 'fa_test', mode)) {
      for (const s of g.steps) if (/^\w+ mcp (add|remove)/.test(s.code ?? '')) expect(s.code).not.toContain('fa_test')
    }
  }
})

it('設定檔不在預設位置時要指定，否則 agent 會讀到另一份索引', () => {
  const custom = { ...info, config: 'D:\\my data\\fileatlas.yaml' }
  for (const id of ['claude-code', 'agy']) expect(code(id, custom)[0]).toContain('"FILEATLAS_CONFIG=D:\\my data\\fileatlas.yaml"')
  expect(code('codex', custom)[0]).toContain('FILEATLAS_CONFIG = "D:\\\\my data\\\\fileatlas.yaml"')
  expect(JSON.parse(code('claude-desktop', custom)[0]!).mcpServers.fileatlas.env.FILEATLAS_CONFIG).toBe(custom.config)
  expect(code('claude-desktop')[0]).not.toContain('FILEATLAS_CONFIG')
})

it('預設用網址連線，並使用目前設定的埠；Claude Desktop 不支援，仍由它自行啟動', () => {
  for (const g of agentGuides(info, 'fa_test')) {
    const all = g.steps.map((s) => s.code).join()
    if (g.id === 'claude-desktop') expect(all).toContain('fileatlas.exe')
    else {
      expect(all).toContain('http://127.0.0.1:8790/mcp')
      expect(all).toMatch(/Bearer (fa_test|PASTE_KEY_HERE)/)
      expect(all).not.toContain('fileatlas.exe')
    }
  }
  expect(JSON.parse(code('opencode', info, 'fa_test', 'http')[0]!).mcp.fileatlas.headers).toEqual({ Authorization: 'Bearer fa_test' })
})

it('skill 只提供給確認過存放位置的 agent', () => {
  expect(skillSteps('claude-code', true, SKILL)!.map((s) => s.code).join()).toContain('name: fileatlas')
  expect(skillSteps('codex', true, SKILL)![0]!.code).toContain('.codex/skills/fileatlas')
  expect(skillSteps('claude-desktop', true, SKILL)).toBeNull()
})

it('讀取目前語言的 skill；讀取失敗要丟出錯誤，不能給使用者空白或錯誤頁的內容', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(new Response('內容')).mockResolvedValueOnce(new Response('nope', { status: 404 }))
  vi.stubGlobal('fetch', fetch)
  expect(await fetchSkill('ja')).toBe('內容')
  expect(fetch).toHaveBeenLastCalledWith('locales/ja/skill.md')
  await expect(fetchSkill('ja')).rejects.toThrow('HTTP 404')
  vi.unstubAllGlobals()
})
