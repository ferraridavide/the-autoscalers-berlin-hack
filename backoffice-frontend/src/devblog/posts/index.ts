import type { DevBlogPost } from '../types'
import { bulkAfterVisitPost } from './bulkAfterVisit'
import { canonicalAuditExportPost } from './canonicalAuditExport'
import { clickhouseOlapObservabilityPost } from './clickhouseOlapObservability'
import { flagDismissalPhotoCorrectionsPost } from './flagDismissalPhotoCorrections'
import { gaussianSplatting3dPost } from './gaussianSplatting3d'
import { lod2RoofIntelPost } from './lod2RoofIntel'
import { phoneAuthDualModePost } from './phoneAuthDualMode'
import { productionHardeningPost } from './productionHardening'
import { publicExportApiKeysPost } from './publicExportApiKeys'
import { sessionAgentPost } from './sessionAgent'
import { singleOriginNginxPost } from './singleOriginNginx'
import { telemetryAndEvalsPost } from './telemetryAndEvals'
import { visionQualityGatePost } from './visionQualityGate'

/**
 * Single data-driven registry for /devblog and /devblog/:slug.
 *
 * To add a new post:
 * 1. Create a new typed post module in `src/devblog/posts/<slug>.ts` exporting a `DevBlogPost`.
 * 2. Import and add it to `DEVBLOG_POSTS` below.
 * To deprecate a superseded post, set `deprecated: true`, `deprecatedReason`, and optional `supersededBySlug`.
 * No page or router code changes are required.
 */
export const DEVBLOG_POSTS: DevBlogPost[] = [
  // Latest developments (Nov 29 — public deploy, service API keys & hardening)
  publicExportApiKeysPost,
  singleOriginNginxPost,
  productionHardeningPost,

  // Active architecture & feature posts
  flagDismissalPhotoCorrectionsPost,
  clickhouseOlapObservabilityPost,
  gaussianSplatting3dPost,
  lod2RoofIntelPost,
  visionQualityGatePost,
  sessionAgentPost,

  // Deprecated / superseded posts (kept for historical context with visual Deprecated badge)
  canonicalAuditExportPost,
  bulkAfterVisitPost,
  telemetryAndEvalsPost,
  phoneAuthDualModePost,
]

export function getDevBlogPostBySlug(slug: string): DevBlogPost | undefined {
  return DEVBLOG_POSTS.find((post) => post.slug === slug)
}
