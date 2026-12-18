export const projectKinds = {
  product: '独立产品',
  'open-source': '开源项目',
  experiment: '技术实验',
  commercial: '商业实践',
}
export const projectStages = {
  building: '开发中',
  active: '持续维护',
  paused: '暂缓更新',
  archived: '已归档',
}

export type ProjectKind = keyof typeof projectKinds
export type ProjectStage = keyof typeof projectStages

// Editorial defaults only for existing published work. Never infer a project's lifecycle.
const originalKinds: Record<string, ProjectKind> = {
  'dev-workflow': 'open-source',
  'forge-harness': 'open-source',
  'luohao-blog': 'product',
  'job-application-workbench': 'product',
  'aigc': 'commercial',
}

export function projectKind(item: { slug: string, kind?: ProjectKind | '' }) {
  return item.kind || (Object.hasOwn(originalKinds, item.slug) ? originalKinds[item.slug] : undefined)
}
