import type { DevBlogPost } from '../types'
import { bulkAfterVisitPost } from './bulkAfterVisit'
import { gaussianSplatting3dPost } from './gaussianSplatting3d'
import { lod2RoofIntelPost } from './lod2RoofIntel'
import { phoneAuthDualModePost } from './phoneAuthDualMode'
import { sessionAgentPost } from './sessionAgent'
import { telemetryAndEvalsPost } from './telemetryAndEvals'
import { visionQualityGatePost } from './visionQualityGate'

/**
 * Single data-driven registry for /devblog and /devblog/:slug.
 *
 * To add a new post:
 * 1. Create a new typed post module in `src/devblog/posts/<slug>.ts` exporting a `DevBlogPost`.
 * 2. Import and add it to `DEVBLOG_POSTS` below.
 * No page or router code changes are required.
 */
export const DEVBLOG_POSTS: DevBlogPost[] = [
  bulkAfterVisitPost,
  telemetryAndEvalsPost,
  gaussianSplatting3dPost,
  lod2RoofIntelPost,
  phoneAuthDualModePost,
  visionQualityGatePost,
  sessionAgentPost,
]

export function getDevBlogPostBySlug(slug: string): DevBlogPost | undefined {
  return DEVBLOG_POSTS.find((post) => post.slug === slug)
}
