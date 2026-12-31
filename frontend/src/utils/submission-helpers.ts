import type { SubmitMode, UploadSettings } from '../api/types'

export const MAX_TAG_COUNT = 12
export const MAX_TAG_LENGTH = 20
export const MIN_DTIME_HOURS = 4
export const MAX_DTIME_HOURS = 360 // 15 天

export interface SubmissionFieldValues {
  title_template: string | null
  tid: number | null
  tid_v2: number | null
  copyright: 1 | 2 | null
  tags: string[] | null
  source: string | null
  desc: string | null
  dynamic: string | null
  cover: string | null
  dtime_seconds: number | null
  no_reprint: boolean | null
  dolby: boolean | null
  lossless_music: boolean | null
  charging_pay: boolean | null
  up_selection_reply: boolean | null
  up_close_reply: boolean | null
  up_close_danmu: boolean | null
  max_parts_per_video: number | null
  submit: SubmitMode | null
}

export interface SubmissionPreviewContext {
  platform: string
  alias: string
  display_name: string
  date?: string
}

/** 将全局上传设置映射为通用表单默认值对象 */
export function uploadSettingsToDefaults(u: UploadSettings): Required<SubmissionFieldValues> {
  return {
    title_template: u.default_title_template,
    tid: u.default_tid,
    tid_v2: u.default_tid_v2,
    copyright: u.default_copyright,
    tags: [...u.default_tags],
    source: u.default_source,
    desc: u.default_desc,
    dynamic: u.default_dynamic,
    cover: u.default_cover,
    dtime_seconds: u.default_dtime_seconds,
    no_reprint: u.default_no_reprint,
    dolby: u.default_dolby,
    lossless_music: u.default_lossless_music,
    charging_pay: u.default_charging_pay,
    up_selection_reply: u.default_up_selection_reply,
    up_close_reply: u.default_up_close_reply,
    up_close_danmu: u.default_up_close_danmu,
    max_parts_per_video: u.max_parts_per_video,
    submit: u.submit,
  }
}

/** 合并全局默认与房间覆写，返回每个字段当前生效值 */
export function resolveEffectiveSubmission(
  values: SubmissionFieldValues,
  defaults?: SubmissionFieldValues,
): SubmissionFieldValues {
  if (!defaults) return values
  return {
    title_template: values.title_template ?? defaults.title_template,
    tid: values.tid ?? defaults.tid,
    tid_v2: values.tid_v2 ?? defaults.tid_v2,
    copyright: values.copyright ?? defaults.copyright,
    tags: values.tags ?? defaults.tags,
    source: values.source ?? defaults.source,
    desc: values.desc ?? defaults.desc,
    dynamic: values.dynamic ?? defaults.dynamic,
    cover: values.cover ?? defaults.cover,
    dtime_seconds: values.dtime_seconds ?? defaults.dtime_seconds,
    no_reprint: values.no_reprint ?? defaults.no_reprint,
    dolby: values.dolby ?? defaults.dolby,
    lossless_music: values.lossless_music ?? defaults.lossless_music,
    charging_pay: values.charging_pay ?? defaults.charging_pay,
    up_selection_reply: values.up_selection_reply ?? defaults.up_selection_reply,
    up_close_reply: values.up_close_reply ?? defaults.up_close_reply,
    up_close_danmu: values.up_close_danmu ?? defaults.up_close_danmu,
    max_parts_per_video: values.max_parts_per_video ?? defaults.max_parts_per_video,
    submit: values.submit ?? defaults.submit,
  }
}

/** 渲染标题、来源、简介与动态模板预览 */
export function renderTemplatePreview(
  template: string | null | undefined,
  ctx: SubmissionPreviewContext,
): string {
  if (!template) return ''
  const now = new Date()
  const yy = String(now.getFullYear()).slice(-2)
  const mm = String(now.getMonth() + 1).padStart(2, '0')
  const dd = String(now.getDate()).padStart(2, '0')
  const dateStr = ctx.date ?? `${yy}${mm}${dd}`
  const display = ctx.display_name.trim() || ctx.alias.trim() || '示例主播'
  return template
    .replaceAll('{platform}', ctx.platform || '抖音')
    .replaceAll('{alias}', ctx.alias || '示例主播')
    .replaceAll('{display_name}', display)
    .replaceAll('{date}', dateStr)
}

/** 校验标签列表合法性（1~12 个，单标签不超过 20 字） */
export function validateTags(tags: string[]): string | null {
  const cleaned = tags.map((t) => t.trim()).filter(Boolean)
  if (cleaned.length === 0) return '至少需要保留 1 个标签'
  if (cleaned.length > MAX_TAG_COUNT) return `标签总数不能超过 ${MAX_TAG_COUNT} 个`
  const tooLong = cleaned.find((t) => t.length > MAX_TAG_LENGTH)
  if (tooLong) return `标签「${tooLong}」超过 ${MAX_TAG_LENGTH} 字上限`
  return null
}

/** 校验定时延迟发布小时数（留空合法，否则须在 4～360 小时内） */
export function validateDtimeHours(hours: number | null): string | null {
  if (hours === null || Number.isNaN(hours)) return null
  if (hours < MIN_DTIME_HOURS || hours > MAX_DTIME_HOURS) {
    return `定时延迟发布须在 ${MIN_DTIME_HOURS} 小时至 15 天（${MAX_DTIME_HOURS} 小时）之间`
  }
  return null
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  const kb = bytes / 1024
  if (kb < 1024) return `${kb.toFixed(1)} KB`
  const mb = kb / 1024
  if (mb < 1024) return `${mb.toFixed(2)} MB`
  return `${(mb / 1024).toFixed(2)} GiB`
}
