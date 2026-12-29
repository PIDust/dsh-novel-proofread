/**
 * Type declarations for dsh-novel-proofread plugin.
 * Pure local novel toolkit: txt proofreading + Duokan-style EPUB building.
 */

export declare const name: 'dsh-novel-proofread'
export declare const version: '1.1.1'

export declare function apply(ctx: unknown): void

export interface NovelProofreadSkillDef {
  id: 'novel-proofread'
  name: '小说校对'
  type: 'python-skill'
  entry: string
  main: 'proofread.py'
  description: string
  commands: string[]
  requires: string[]
}

export interface DuokanSkillDef {
  id: 'duokan-epub'
  name: '多看 EPUB 制作'
  type: 'python-skill'
  entry: string
  main: 'extract.py'
  description: string
  commands: string[]
  requires: string[]
}

export interface NovelProofreadContext {
  novelProofreadSkillDir?: string
  duokanSkillDir?: string
}
