import type { FlowchartEdge, FlowchartNode, FlowchartNodeTone, FlowchartSpec } from '../types'

const NODE_W = 196
const NODE_H = 62
const GAP_X = 56
const GAP_Y = 54
const PAD_X = 24
const PAD_Y = 24

const TONE_PALETTE: Record<
  FlowchartNodeTone,
  { fill: string; stroke: string; title: string; sub: string }
> = {
  slate: { fill: '#ffffff', stroke: '#cbd5e1', title: '#0f172a', sub: '#64748b' },
  dark: { fill: '#0f172a', stroke: '#0f172a', title: '#ffffff', sub: '#cbd5e1' },
  sky: { fill: '#f0f9ff', stroke: '#38bdf8', title: '#0c4a6e', sub: '#0369a1' },
  emerald: { fill: '#ecfdf5', stroke: '#10b981', title: '#064e3b', sub: '#047857' },
  amber: { fill: '#fffbeb', stroke: '#f59e0b', title: '#78350f', sub: '#b45309' },
  rose: { fill: '#fff1f2', stroke: '#fb7185', title: '#881337', sub: '#be123c' },
  indigo: { fill: '#eef2ff', stroke: '#818cf8', title: '#312e81', sub: '#4338ca' },
}

const EDGE_COLOR: Record<NonNullable<FlowchartEdge['tone']>, string> = {
  slate: '#64748b',
  emerald: '#059669',
  rose: '#e11d48',
  amber: '#d97706',
  sky: '#0284c7',
  indigo: '#4f46e5',
}

interface BoxGeometry {
  x: number
  y: number
  w: number
  h: number
  cx: number
  cy: number
}

function getNodeBox(node: FlowchartNode): BoxGeometry {
  const span = Math.max(1, node.colSpan ?? 1)
  const w = span * NODE_W + (span - 1) * GAP_X
  const h = NODE_H
  const x = PAD_X + node.col * (NODE_W + GAP_X)
  const y = PAD_Y + node.row * (NODE_H + GAP_Y)
  return { x, y, w, h, cx: x + w / 2, cy: y + h / 2 }
}

function computeEdgePath(
  from: BoxGeometry,
  to: BoxGeometry
): { d: string; labelX: number; labelY: number } {
  const sameRow = Math.abs(from.cy - to.cy) < 10
  const sameCol = Math.abs(from.cx - to.cx) < 10

  if (sameRow) {
    const forward = to.cx >= from.cx
    const x1 = forward ? from.x + from.w : from.x
    const y1 = from.cy
    const x2 = forward ? to.x : to.x + to.w
    const y2 = to.cy
    return {
      d: `M ${x1} ${y1} L ${x2} ${y2}`,
      labelX: (x1 + x2) / 2,
      labelY: y1 - 8,
    }
  }

  if (sameCol) {
    const downward = to.cy >= from.cy
    const x1 = from.cx
    const y1 = downward ? from.y + from.h : from.y
    const x2 = to.cx
    const y2 = downward ? to.y : to.y + to.h
    return {
      d: `M ${x1} ${y1} L ${x2} ${y2}`,
      labelX: x1 + 6,
      labelY: (y1 + y2) / 2,
    }
  }

  // Orthogonal elbow connector between different rows & columns
  const downward = to.cy > from.cy
  const startX = from.cx
  const startY = downward ? from.y + from.h : from.y
  const endX = to.cx
  const endY = downward ? to.y : to.y + to.h
  const midY = (startY + endY) / 2

  return {
    d: `M ${startX} ${startY} L ${startX} ${midY} L ${endX} ${midY} L ${endX} ${endY}`,
    labelX: (startX + endX) / 2,
    labelY: midY - 7,
  }
}

function truncateText(text: string, maxChars: number): string {
  if (text.length <= maxChars) return text
  return `${text.slice(0, maxChars - 1)}…`
}

export function FlowchartDiagram({ spec }: { spec: FlowchartSpec }) {
  const width = PAD_X * 2 + spec.cols * NODE_W + Math.max(0, spec.cols - 1) * GAP_X
  const height = PAD_Y * 2 + spec.rows * NODE_H + Math.max(0, spec.rows - 1) * GAP_Y

  const boxById = new Map<string, BoxGeometry>()
  for (const node of spec.nodes) {
    boxById.set(node.id, getNodeBox(node))
  }

  return (
    <figure className="my-6 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 bg-slate-50/80 px-4 py-2.5">
        <span className="text-xs font-semibold tracking-tight text-slate-800">{spec.title}</span>
        <span className="rounded-full bg-white px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-slate-500 ring-1 ring-inset ring-slate-200">
          Architecture Flow
        </span>
      </div>

      <div className="rsc-scrollbar overflow-x-auto bg-[radial-gradient(#e2e8f0_1px,transparent_1px)] [background-size:16px_16px] p-3 sm:p-4">
        <svg
          viewBox={`0 0 ${width} ${height}`}
          className="mx-auto block h-auto w-full"
          style={{ minWidth: `${Math.min(width, 620)}px`, maxWidth: `${width}px` }}
          role="img"
          aria-label={`${spec.title}: ${spec.caption}`}
        >
          <defs>
            {(['slate', 'emerald', 'rose', 'amber', 'sky', 'indigo'] as const).map((tone) => (
              <marker
                key={tone}
                id={`arrow-${spec.id}-${tone}`}
                viewBox="0 0 10 10"
                refX="8.5"
                refY="5"
                markerWidth="6.5"
                markerHeight="6.5"
                orient="auto-start-reverse"
              >
                <path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill={EDGE_COLOR[tone]} />
              </marker>
            ))}
          </defs>

          {/* Edges */}
          {spec.edges.map((edge, idx) => {
            const fromBox = boxById.get(edge.from)
            const toBox = boxById.get(edge.to)
            if (!fromBox || !toBox) return null
            const tone = edge.tone ?? 'slate'
            const color = EDGE_COLOR[tone]
            const { d, labelX, labelY } = computeEdgePath(fromBox, toBox)
            const isVertical = Math.abs(fromBox.cx - toBox.cx) < 10

            return (
              <g key={`${edge.from}-${edge.to}-${idx}`}>
                <path
                  d={d}
                  fill="none"
                  stroke={color}
                  strokeWidth="1.75"
                  strokeDasharray={edge.dashed ? '5 4' : undefined}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  markerEnd={`url(#arrow-${spec.id}-${tone})`}
                />
                {edge.label && (
                  <g>
                    <rect
                      x={isVertical ? labelX - 2 : labelX - edge.label.length * 3.1 - 6}
                      y={labelY - 10}
                      width={edge.label.length * 6.2 + 12}
                      height={16}
                      rx={8}
                      fill="#ffffff"
                      stroke="#e2e8f0"
                      strokeWidth="1"
                    />
                    <text
                      x={isVertical ? labelX + 4 : labelX}
                      y={labelY + 1}
                      textAnchor={isVertical ? 'start' : 'middle'}
                      fontSize="9.5"
                      fontWeight="600"
                      fill={color}
                      style={{ fontFamily: 'var(--rsc-font-sans)' }}
                    >
                      {edge.label}
                    </text>
                  </g>
                )}
              </g>
            )
          })}

          {/* Nodes */}
          {spec.nodes.map((node) => {
            const box = boxById.get(node.id)
            if (!box) return null
            const palette = TONE_PALETTE[node.tone ?? 'slate']
            const rx = node.shape === 'pill' ? 31 : 12
            const maxTitleChars = Math.floor((box.w - 20) / 6.8)
            const maxSubChars = Math.floor((box.w - 20) / 5.7)

            return (
              <g key={node.id}>
                <rect
                  x={box.x}
                  y={box.y}
                  width={box.w}
                  height={box.h}
                  rx={rx}
                  fill={palette.fill}
                  stroke={palette.stroke}
                  strokeWidth={node.shape === 'decision' ? '2' : '1.5'}
                  strokeDasharray={node.shape === 'decision' ? '6 3' : undefined}
                />
                <text
                  x={box.cx}
                  y={node.sublabel ? box.cy - 6 : box.cy + 4}
                  textAnchor="middle"
                  fontSize="11.5"
                  fontWeight="700"
                  fill={palette.title}
                  style={{ fontFamily: 'var(--rsc-font-sans)' }}
                >
                  {truncateText(node.label, maxTitleChars)}
                </text>
                {node.sublabel && (
                  <text
                    x={box.cx}
                    y={box.cy + 12}
                    textAnchor="middle"
                    fontSize="9.8"
                    fontWeight="500"
                    fill={palette.sub}
                    style={{ fontFamily: 'var(--rsc-font-mono)' }}
                  >
                    {truncateText(node.sublabel, maxSubChars)}
                  </text>
                )}
              </g>
            )
          })}
        </svg>
      </div>

      <figcaption className="border-t border-slate-100 bg-white px-4 py-2.5 text-xs text-slate-500">
        {spec.caption}
      </figcaption>
    </figure>
  )
}
