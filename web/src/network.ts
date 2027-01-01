import { forceSimulation, forceManyBody, forceLink, forceCollide } from 'd3-force'
import type { Network } from '../contract/types'

type Point = { x: number; y: number }
type Box = Point & { w: number; h: number }
type Segment = [Point, Point]

export function layout(n: Network, width: number, height: number) {
  // Start the neighbours around the subject in roster order, then let ties pull them together.
  let index = 0
  const count = n.nodes.filter((p) => !p.centre).length
  const nodes = n.nodes.map((p) => {
    const angle = (2 * Math.PI * index) / Math.max(1, count)
    if (!p.centre) index++
    return {
      ...p,
      x: p.centre ? 0 : 140 * Math.cos(angle),
      y: p.centre ? 0 : 140 * Math.sin(angle),
      fx: p.centre ? 0 : null,
      fy: p.centre ? 0 : null,
    }
  })
  const links = n.edges.map((e) => ({ ...e }))
  const large = nodes.length > 60
  forceSimulation(nodes)
    .force(
      'links',
      forceLink<(typeof nodes)[number], (typeof links)[number]>(links)
        .id((d) => d.id)
        .distance(140),
    )
    .force('charge', forceManyBody().strength(-160))
    .force('collide', forceCollide(large ? 14 : 46))
    .stop()
    .tick(120)

  function fit(axis: 'x' | 'y', length: number, margin: number) {
    const values = nodes.map((p) => p[axis])
    const min = Math.min(...values),
      span = Math.max(...values) - min
    for (const p of nodes)
      p[axis] = span < 10 ? length / 2 : margin + ((p[axis] - min) * (length - margin * 2)) / span
  }
  fit('x', width, large ? 24 : Math.min(84, width * 0.15))
  fit('y', height, n.clusters.length ? 56 : 40)
  const points = new Map(nodes.map((p) => [p.id, p]))
  // Two profiles can have a tie, payments and a wallet in common. Side by side, each can be seen and chosen.
  const between = Map.groupBy(n.edges, (e) => [e.source, e.target].sort().join(' '))
  const segments = n.edges.map((e): Segment => {
    const a = points.get(e.source)!,
      b = points.get(e.target)!,
      beside = between.get([e.source, e.target].sort().join(' '))!,
      // Measured from the same end whichever way a line runs.
      way = e.source < e.target ? 1 : -1,
      shift = ((beside.indexOf(e) - (beside.length - 1) / 2) * 9 * way) / (Math.hypot(b.x - a.x, b.y - a.y) || 1),
      move = (p: Point) => ({ x: p.x - (b.y - a.y) * shift, y: p.y + (b.x - a.x) * shift })
    return [move(a), move(b)]
  })
  const taken: Box[] = nodes.map(({ x, y }) => ({ x, y, w: 16, h: 16 }))

  // Half extents. Test the box axes and the normal of each line segment.
  function free({ x, y, w, h }: Box) {
    return (
      !taken.some((b) => Math.abs(x - b.x) < w + b.w && Math.abs(y - b.y) < h + b.h) &&
      !segments.some(([a, b]) => {
        const dx = b.x - a.x,
          dy = b.y - a.y
        return (
          Math.abs(x - (a.x + b.x) / 2) <= w + Math.abs(dx) / 2 &&
          Math.abs(y - (a.y + b.y) / 2) <= h + Math.abs(dy) / 2 &&
          Math.abs(dx * (y - a.y) - dy * (x - a.x)) <= w * Math.abs(dy) + h * Math.abs(dx)
        )
      })
    )
  }
  function place(p: Point, text: string, hover = false) {
    const w = Math.min(Array.from(text).length * 4 + 5, width / 2),
      h = 11
    const position = (dx: number, dy: number) => ({
      x: Math.max(w, Math.min(width - w, p.x + dx)),
      y: Math.max(h, Math.min(height - h, p.y + dy)),
      w,
      h,
    })
    const outward = p.y < height / 2 ? -1 : 1
    const first = position(0, outward * 29)
    if (!hover) {
      for (const dy of [29 * outward, -29 * outward, 0, 42 * outward, -42 * outward]) {
        const offset = dy === 0 ? w + 18 : w / 2
        for (const dx of [0, offset, -offset, w, -w]) {
          const box = position(dx, dy)
          if (!free(box)) continue
          taken.push(box)
          return { ...box, text, hover: false }
        }
      }
    }
    return { ...first, text, hover: true }
  }
  const clusters = n.clusters.map((c) => {
    const members = c.ids.flatMap((id) => points.get(id) ?? [])
    if (!members.length) return null
    const top = members.reduce((a, b) => (a.y < b.y ? a : b))
    return { members, label: place({ x: top.x, y: top.y - 10 }, 'Suggested cluster') }
  })
  const labels = new Map(
    nodes.map((p) => {
      const chars = Array.from(p.name)
      return [p.id, place(p, chars.length > 20 ? chars.slice(0, 18).join('') + '…' : p.name, large)]
    }),
  )
  // A line found by a machine says so, and one for money says how much.
  const notes = new Map(
    n.edges.flatMap((e, i) => {
      const text = e.suggested ? 'Suggested' : e.kind === 'PAYMENT' ? e.label.replace(/^paid /, '') : ''
      if (!text || large) return []
      const [a, b] = segments[i]
      return [
        [
          e.id,
          place({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }, text.length > 24 ? text.slice(0, 23) + '…' : text),
        ] as const,
      ]
    }),
  )
  return { points, labels, notes, clusters, lines: new Map(n.edges.map((e, i) => [e.id, segments[i]])) }
}
