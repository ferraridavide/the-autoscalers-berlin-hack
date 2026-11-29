export type FlowchartNodeTone =
  | 'slate'
  | 'dark'
  | 'sky'
  | 'emerald'
  | 'amber'
  | 'rose'
  | 'indigo'

export interface FlowchartNode {
  id: string
  label: string
  sublabel?: string
  /** Grid column (0-based) */
  col: number
  /** Grid row (0-based) */
  row: number
  /** Optional column span (defaults to 1) */
  colSpan?: number
  tone?: FlowchartNodeTone
  shape?: 'rect' | 'pill' | 'decision'
}

export interface FlowchartEdge {
  from: string
  to: string
  label?: string
  dashed?: boolean
  tone?: 'slate' | 'emerald' | 'rose' | 'amber' | 'sky' | 'indigo'
}

export interface FlowchartSpec {
  id: string
  title: string
  caption: string
  cols: number
  rows: number
  nodes: FlowchartNode[]
  edges: FlowchartEdge[]
}

export interface PostScreenshot {
  src: string
  alt: string
  caption: string
  routeHint?: string
}

export interface CodeBlockSpec {
  language: string
  filename?: string
  code: string
}

export type ContentBlock =
  | { type: 'paragraph'; text: string }
  | { type: 'bullets'; items: string[] }
  | { type: 'code'; block: CodeBlockSpec }
  | { type: 'callout'; tone: 'info' | 'warning'; title: string; text: string }
  | { type: 'screenshot'; screenshot: PostScreenshot }
  | { type: 'flowchart'; flowchart: FlowchartSpec }

export interface DevBlogPost {
  slug: string
  title: string
  date: string
  summary: string
  tags: string[]
  readingTimeMinutes: number
  /** Marks posts superseded by major architecture rewrites or removed assumptions. */
  deprecated?: boolean
  deprecatedReason?: string
  supersededBySlug?: string
  coverScreenshot: PostScreenshot
  relatedFiles: string[]
  sections: {
    problem: ContentBlock[]
    reasoning: ContentBlock[]
    solution: ContentBlock[]
  }
}
