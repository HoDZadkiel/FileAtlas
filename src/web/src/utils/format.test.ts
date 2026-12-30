import { describe, expect, it } from 'vitest'
import { dateInputToIso, formatBytes, formatNumber, formatRelative, formatShare, formatTime, parentPath } from './format'

describe('formatBytes', () => {
  it('handles empty values', () => {
    expect(formatBytes(null)).toBe('—')
    expect(formatBytes(undefined)).toBe('—')
  })
  it('formats with binary units', () => {
    expect(formatBytes(0)).toBe('0 B')
    expect(formatBytes(1023)).toBe('1023 B')
    expect(formatBytes(1024)).toBe('1.0 KB')
    expect(formatBytes(1536)).toBe('1.5 KB')
    expect(formatBytes(20 * 1024 * 1024)).toBe('20 MB')
    expect(formatBytes(5 * 1024 ** 4)).toBe('5.0 TB')
  })
})

describe('formatShare', () => {
  it('有大小但不到 1% 時不寫成 0%', () => {
    expect(formatShare(1, 1000)).toBe('<1%')
    expect(formatShare(0, 1000)).toBe('0%')
    expect(formatShare(250, 1000)).toBe('25%')
    expect(formatShare(0, 0)).toBe('0%')
  })
})

describe('formatTime', () => {
  it('formats local time as YYYY-MM-DD HH:mm', () => {
    const d = new Date(2026, 0, 2, 3, 4)
    expect(formatTime(d.toISOString())).toBe('2026-01-02 03:04')
  })
  it('passes through invalid input', () => {
    expect(formatTime(null)).toBe('—')
    expect(formatTime('not-a-date')).toBe('not-a-date')
  })
})

describe('formatRelative', () => {
  const now = new Date(2026, 5, 15, 12, 0).getTime()
  const ago = (ms: number) => new Date(now - ms).toISOString()
  it('uses relative units', () => {
    expect(formatRelative(ago(10_000), now)).toBe('剛剛')
    expect(formatRelative(ago(5 * 60_000), now)).toBe('5 分鐘前')
    expect(formatRelative(ago(3 * 3600_000), now)).toBe('3 小時前')
    expect(formatRelative(ago(2 * 86400_000), now)).toBe('2 天前')
  })
  it('falls back to a date after 30 days', () => {
    expect(formatRelative(ago(40 * 86400_000), now)).toMatch(/^\d{4}-\d{2}-\d{2}$/)
  })
})

describe('misc', () => {
  it('formatNumber groups digits', () => {
    expect(formatNumber(1234567)).toBe('1,234,567')
    expect(formatNumber(null)).toBe('0')
  })
  it('parentPath', () => {
    expect(parentPath('a/b/c.txt')).toBe('a/b')
    expect(parentPath('c.txt')).toBe('')
  })
  it('dateInputToIso uses local midnight', () => {
    expect(dateInputToIso('')).toBeNull()
    expect(dateInputToIso('2026-03-04')).toBe(new Date(2026, 2, 4).toISOString())
  })
})
