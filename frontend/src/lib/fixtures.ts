import checkInProgressRaw from '@fixtures/check_in_progress.json'
import checkSubmittedRaw from '@fixtures/check_submitted.json'
import evalLatestRaw from '@fixtures/eval_latest.json'
import type { Check, EvalResults } from '../types'

export const fixtureInProgress = checkInProgressRaw as unknown as Check
export const fixtureSubmitted = checkSubmittedRaw as unknown as Check
export const fixtureEvalLatest = evalLatestRaw as unknown as EvalResults
