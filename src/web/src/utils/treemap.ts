// 容量圖的排版（squarified treemap）：每塊的面積與大小成正比，並盡量接近正方形，文字才放得下。
export interface Rect<T> {
  item: T
  x: number
  y: number
  w: number
  h: number
}

/** 大小是 0 的項目沒有面積，不會出現在結果中。 */
export function treemap<T>(items: T[], size: (item: T) => number, width: number, height: number): Rect<T>[] {
  const sorted = items.filter((x) => size(x) > 0).sort((a, b) => size(b) - size(a))
  const total = sorted.reduce((sum, x) => sum + size(x), 0)
  if (!total || width <= 0 || height <= 0) return []
  let left = sorted.map((item) => ({ item, area: (size(item) / total) * width * height }))

  const out: Rect<T>[] = []
  let [x, y, w, h] = [0, 0, width, height]
  while (left.length) {
    // 沿著短邊排一列；再加一塊會讓形狀變差時就換下一列
    const side = Math.max(Math.min(w, h), 1e-9) // 剩下的空間可能因為捨入誤差變成 0
    let count = 0
    let sum = 0
    let largest = 0
    let worst = Infinity
    for (const { area } of left) {
      const next = sum + area
      largest ||= area
      const ratio = Math.max((side * side * largest) / (next * next), (next * next) / (side * side * area))
      if (count && ratio > worst) break
      worst = ratio
      sum = next
      count += 1
    }
    const thick = sum / side
    let offset = 0
    for (const { item, area } of left.slice(0, count)) {
      const len = area / thick
      out.push(w >= h ? { item, x, y: y + offset, w: thick, h: len } : { item, x: x + offset, y, w: len, h: thick })
      offset += len
    }
    left = left.slice(count)
    if (w >= h) {
      x += thick
      w -= thick
    } else {
      y += thick
      h -= thick
    }
  }
  return out
}
