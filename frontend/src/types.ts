/**
 * Shared TypeScript contracts mirroring backend/app/models.py (Phase 0).
 */

export type Audience = 'homeowner' | 'guided' | 'installer'
export type CheckMode = 'homeowner' | 'consultant'
export type Speaker = 'bot' | 'homeowner' | 'consultant'
export type EvidenceType = 'voice' | 'photo' | 'installer' | 'mirrored' | 'derived'
export type ItemStatus =
  | 'complete'
  | 'needs_more'
  | 'conflict'
  | 'installer_todo'
  | 'not_applicable'
  | 'hidden'
export type ItemSource = 'ai' | 'installer' | 'mirrored'
export type PointVerdict = 'complete' | 'needs_more' | 'conflict' | 'skipped'
export type FlagLevel = 'low' | 'medium' | 'high'
export type DecisionSuggestion = 'approve' | 'call' | 'visit'
export type DecisionChoice = 'approve' | 'call' | 'visit' | 'more_requested'
export type CheckStatus =
  | 'in_progress'
  | 'submitted'
  | 'approved'
  | 'call'
  | 'visit'
  | 'more_requested'

export interface Point {
  point_id: string
  title: string
  block: string
  segment: string
  item_ids: string[]
  audience: Audience
  script: string
  consultant_script?: string | null
  criteria: string[]
  derive?: Record<string, unknown> | null
  critical: boolean
}

export interface Turn {
  turn_id: string
  check_id: string
  point_id: string
  speaker: Speaker
  text: string
  audio_file?: string | null
  photo_files: string[]
  at: string
}

export interface PhotoQuality {
  blur: number
  brightness: number
  width?: number | null
  height?: number | null
  issues: string[]
  spoken_reasons: string[]
}

export interface Observation {
  key: string
  value: unknown
  confidence: number
}

export interface PhotoCheck {
  file: string
  sha: string
  slot_part_id?: string | null
  slot_confidence: number
  on_target: boolean
  what_is_wrong?: string | null
  quality: PhotoQuality
  clear: boolean
  observations: Observation[]
}

export interface Evidence {
  type: EvidenceType
  turn_id?: string | null
  file?: string | null
  quote?: string | null
}

export interface FilledItem {
  item_id: string
  title: string
  value: unknown
  display_value?: string | null
  confidence: number
  evidence: Evidence[]
  superseded: Evidence[]
  status: ItemStatus
  source: ItemSource
  note?: string | null
}

export interface RetakeRequest {
  file: string
  reason: string
}

export interface PointCheck {
  point_id: string
  title: string
  verdict: PointVerdict
  missing: string[]
  retake: RetakeRequest[]
  conflicts: string[]
  attempts: number
  items: Record<string, FilledItem>
  photo_checks: PhotoCheck[]
  reply_text: string
}

export interface Flag {
  flag_id: string
  level: FlagLevel
  text: string
  item_ids: string[]
  evidence: Evidence[]
  needs_site_visit: boolean
  guidance_url?: string | null
}

export interface MismatchReason {
  text: string
  weight: number
  item_ids: string[]
}

export interface Mismatch {
  score: number
  reasons: MismatchReason[]
  suggestion: DecisionSuggestion
}

export interface Decision {
  by: string
  at: string
  choice: DecisionChoice
  note?: string | null
}

export interface Check {
  check_id: string
  token: string
  address: string
  homeowner_name?: string | null
  mode: CheckMode
  status: CheckStatus
  current_point_id?: string | null
  requested_point_ids: string[]
  installer_note?: string | null
  total_points: number
  completed_points: number
  points: Record<string, PointCheck>
  turns: Turn[]
  flags: Flag[]
  mismatch: Mismatch
  decision?: Decision | null
  created_at: string
  updated_at: string
}

export interface EvalFailure {
  case_id: string
  point_id: string
  expected: string
  got: string
  reason: string
}

export interface SimulatedRun {
  case_id: string
  home: string
  persona: 'accurate' | 'sloppy'
  value_accuracy: number
  expected_decision: DecisionSuggestion
  suggested_decision: DecisionSuggestion
  turns: number
  mismatch_score: number
  passed: boolean
}

export interface EvalResults {
  generated_at: string
  is_fixture?: boolean
  point_cases: {
    total: number
    verdict_accuracy: number
    missing_recall: number
    retake_precision: number
    value_accuracy: number
    flag_recall: number
    median_turn_seconds: number
    failures: EvalFailure[]
  }
  simulated_homeowners: {
    decision_accuracy: number
    runs: SimulatedRun[]
  }
}
