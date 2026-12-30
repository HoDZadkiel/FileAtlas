import { describe, expect, it } from 'vitest'
import { treemap } from './treemap'

const id = (n: number) => n

describe('treemap', () => {
  it('面積與大小成正比，才能用眼睛比較誰占得多', () => {
    const sizes = [60, 25, 10, 4, 1]
    const rects = treemap(sizes, id, 800, 380)
    for (const r of rects) expect((r.w * r.h) / (800 * 380)).toBeCloseTo(r.item / 100, 6)
  })

  it('方塊不重疊也不超出範圍，包含很多大小懸殊的項目', () => {
    const sizes = Array.from({ length: 200 }, (_, i) => 2 ** (i % 40) + i)
    const rects = treemap(sizes, id, 700, 380)
    expect(rects).toHaveLength(200)
    const e = 1e-6
    for (const [i, a] of rects.entries()) {
      expect(a.x >= -e && a.y >= -e && a.x + a.w <= 700 + e && a.y + a.h <= 380 + e).toBe(true)
      for (const b of rects.slice(i + 1)) {
        const overlap = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x) > e && Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y) > e
        expect(overlap).toBe(false)
      }
    }
  })

  it('大小相近時接近正方形，文字才放得下', () => {
    for (const r of treemap(Array(12).fill(5), id, 800, 380)) expect(Math.max(r.w / r.h, r.h / r.w)).toBeLessThan(2)
  })

  it('大小相差極大時，每個方塊仍是有效的數字', () => {
    const rects = treemap([5e13, 3, 2, 1, 1, 1], id, 733, 380)
    expect(rects).toHaveLength(6)
    for (const r of rects) expect([r.x, r.y, r.w, r.h].every((n) => Number.isFinite(n) && n >= 0)).toBe(true)
  })

  it('沒有大小或還沒量到寬度時不畫', () => {
    expect(treemap([0, 0], id, 800, 380)).toEqual([])
    expect(treemap([5], id, 0, 380)).toEqual([])
    expect(treemap([5, 0], id, 100, 100)).toHaveLength(1)
  })
})
