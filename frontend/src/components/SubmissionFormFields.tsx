import { useMemo, useState } from 'react'
import { ChevronDown, ChevronRight, ImagePlus, RotateCcw, Sparkles, X } from 'lucide-react'
import type { CategoryGroup, CoverItem, SubmitMode } from '../api/types'
import {
  MAX_TAG_COUNT,
  MAX_TAG_LENGTH,
  type SubmissionFieldValues,
  type SubmissionPreviewContext,
  renderTemplatePreview,
  resolveEffectiveSubmission,
  validateDtimeHours,
  validateTags,
} from '../utils/submission-helpers'

interface SubmissionFormFieldsProps {
  mode: 'global' | 'room'
  values: SubmissionFieldValues
  globalDefaults?: SubmissionFieldValues
  onChange: (next: SubmissionFieldValues) => void
  previewContext: SubmissionPreviewContext
  categoriesTree: CategoryGroup[]
  categoriesError?: string | null
  covers: CoverItem[]
  onUploadCover?: (file: File) => Promise<CoverItem>
  onRecommendTags?: (title: string, tid: number) => Promise<string[]>
  isOnlySelf?: boolean
  onChangeOnlySelf?: (val: boolean) => void
}

const TEMPLATE_VARS = [
  { token: '{display_name}', label: '主播显示名' },
  { token: '{alias}', label: '房间别名' },
  { token: '{platform}', label: '直播平台' },
  { token: '{date}', label: '录播日期 YYMMDD' },
]

export function SubmissionFormFields({
  mode,
  values,
  globalDefaults,
  onChange,
  previewContext,
  categoriesTree,
  categoriesError,
  covers,
  onUploadCover,
  onRecommendTags,
  isOnlySelf = false,
  onChangeOnlySelf,
}: SubmissionFormFieldsProps) {
  const [showAdvanced, setShowAdvanced] = useState(false)
  const [tagInput, setTagInput] = useState('')
  const [tagError, setTagError] = useState<string | null>(null)
  const [loadingTags, setLoadingTags] = useState(false)
  const [uploadingCover, setUploadingCover] = useState(false)

  const isRoom = mode === 'room'
  const effective = useMemo(
    () => resolveEffectiveSubmission(values, globalDefaults),
    [values, globalDefaults],
  )

  const isOverridden = <K extends keyof SubmissionFieldValues>(field: K) =>
    isRoom && values[field] !== null && values[field] !== undefined

  const patchField = <K extends keyof SubmissionFieldValues>(
    field: K,
    val: SubmissionFieldValues[K],
  ) => {
    onChange({ ...values, [field]: val })
  }

  const resetField = <K extends keyof SubmissionFieldValues>(field: K) => {
    if (!isRoom) return
    onChange({ ...values, [field]: null })
  }

  // 计算当前选中分区所属父级
  const selectedParentId = useMemo(() => {
    const tid = effective.tid
    if (!tid) return categoriesTree[0]?.id ?? 0
    for (const group of categoriesTree) {
      if (group.children.some((c) => c.id === tid)) {
        return group.id
      }
    }
    return categoriesTree[0]?.id ?? 0
  }, [categoriesTree, effective.tid])

  const activeParent = useMemo(
    () => categoriesTree.find((g) => g.id === selectedParentId) ?? categoriesTree[0],
    [categoriesTree, selectedParentId],
  )

  const renderedTitle = renderTemplatePreview(effective.title_template, previewContext)
  const renderedDesc = renderTemplatePreview(effective.desc, previewContext)
  const currentTags = effective.tags ?? []
  const tagsValidationError = validateTags(currentTags)

  const dtimeHours =
    effective.dtime_seconds !== null && effective.dtime_seconds !== undefined
      ? Number((effective.dtime_seconds / 3600).toFixed(2))
      : null
  const dtimeError = validateDtimeHours(dtimeHours)

  const hasInteractionFlags = Boolean(
    effective.up_selection_reply || effective.up_close_reply || effective.up_close_danmu,
  )
  const interactionNeedsApp = hasInteractionFlags && effective.submit !== 'app'

  const matchedCover = covers.find((c) => c.path === effective.cover)

  const handleAddTags = (raw: string) => {
    const pieces = raw
      .split(/[,，\n]/)
      .map((s) => s.trim())
      .filter(Boolean)
    if (pieces.length === 0) return

    const next = [...currentTags]
    for (const piece of pieces) {
      if (piece.length > MAX_TAG_LENGTH) {
        setTagError(`单个标签「${piece}」不能超过 ${MAX_TAG_LENGTH} 字`)
        return
      }
      if (!next.includes(piece)) {
        if (next.length >= MAX_TAG_COUNT) {
          setTagError(`最多只能添加 ${MAX_TAG_COUNT} 个标签`)
          return
        }
        next.push(piece)
      }
    }
    setTagError(null)
    setTagInput('')
    patchField('tags', next)
  }

  const handleRemoveTag = (tag: string) => {
    const next = currentTags.filter((t) => t !== tag)
    if (next.length === 0) {
      setTagError('至少保留 1 个标签')
      return
    }
    setTagError(null)
    patchField('tags', next)
  }

  const handleFetchRecommendTags = async () => {
    if (!onRecommendTags) return
    const tid = effective.tid ?? 65
    const title = renderedTitle || previewContext.display_name || '直播回放'
    setLoadingTags(true)
    setTagError(null)
    try {
      const rec = await onRecommendTags(title, tid)
      if (rec.length === 0) {
        setTagError('B 站未返回推荐标签，可手动输入')
        return
      }
      const merged = [...currentTags]
      for (const item of rec) {
        if (merged.length >= MAX_TAG_COUNT) break
        if (item.length <= MAX_TAG_LENGTH && !merged.includes(item)) {
          merged.push(item)
        }
      }
      patchField('tags', merged)
    } catch (err) {
      setTagError(err instanceof Error ? err.message : '拉取推荐标签失败')
    } finally {
      setLoadingTags(false)
    }
  }

  const handleCoverFile = async (file: File) => {
    if (!onUploadCover) return
    setUploadingCover(true)
    try {
      const item = await onUploadCover(file)
      patchField('cover', item.path)
    } finally {
      setUploadingCover(false)
    }
  }

  const renderLabel = <K extends keyof SubmissionFieldValues>(
    label: string,
    field: K,
    extraHint?: string,
  ) => (
    <div className="mb-1 flex items-center justify-between gap-2">
      <div className="flex items-center gap-2">
        <span className="text-sm font-medium text-slate-700">{label}</span>
        {isRoom && (
          <span
            className={
              isOverridden(field)
                ? 'rounded bg-indigo-100 px-1.5 py-0.5 text-xs font-medium text-indigo-700'
                : 'rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-500'
            }
          >
            {isOverridden(field) ? '已覆写' : '继承全局'}
          </span>
        )}
        {extraHint && <span className="text-xs text-slate-400">{extraHint}</span>}
      </div>
      {isOverridden(field) && (
        <button
          type="button"
          onClick={() => resetField(field)}
          className="inline-flex items-center gap-1 text-xs text-slate-500 hover:text-indigo-600"
        >
          <RotateCcw className="h-3 w-3" />
          恢复继承
        </button>
      )}
    </div>
  )

  return (
    <div className="space-y-4">
      {/* 标题模板与预览 */}
      <div>
        {renderLabel('新开稿件标题模板', 'title_template')}
        <input
          type="text"
          value={effective.title_template ?? ''}
          onChange={(e) => patchField('title_template', e.target.value)}
          placeholder="{display_name}的直播回放_{date}"
          className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none"
        />
        <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs text-slate-500">
          <span>可用变量：</span>
          {TEMPLATE_VARS.map((v) => (
            <button
              key={v.token}
              type="button"
              onClick={() => patchField('title_template', `${effective.title_template ?? ''}${v.token}`)}
              className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 font-mono text-slate-600 hover:border-indigo-300 hover:text-indigo-600"
              title={`点击插入：${v.label}`}
            >
              {v.token}
            </button>
          ))}
        </div>
        <p className="mt-1 text-xs text-slate-500">
          实时预览：<span className="font-medium text-slate-800">{renderedTitle || '（空）'}</span>
        </p>
      </div>

      {/* 投稿分区（支持二级联动与无账号数字 ID 降级） */}
      <div>
        {renderLabel('投稿分区', 'tid', categoriesTree.length > 0 ? 'B 站二级分区' : '数字分区 ID')}
        {categoriesTree.length > 0 ? (
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <select
              aria-label="主分区"
              value={activeParent?.id ?? ''}
              onChange={(e) => {
                const pid = Number(e.target.value)
                const group = categoriesTree.find((g) => g.id === pid)
                if (group && group.children.length > 0) {
                  patchField('tid', group.children[0].id)
                }
              }}
              className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none"
            >
              {categoriesTree.map((g) => (
                <option key={g.id} value={g.id}>
                  {g.name}
                </option>
              ))}
            </select>
            <select
              aria-label="子分区"
              value={effective.tid ?? ''}
              onChange={(e) => patchField('tid', Number(e.target.value))}
              className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none"
            >
              {(activeParent?.children ?? []).map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name} ({c.id})
                </option>
              ))}
            </select>
          </div>
        ) : (
          <div className="space-y-1">
            <input
              type="number"
              min={1}
              aria-label="分区数字 ID"
              value={effective.tid ?? 65}
              onChange={(e) => patchField('tid', Math.max(1, Number(e.target.value) || 65))}
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none"
            />
            <p className="text-xs text-amber-600">
              {categoriesError
                ? `未拉取到线上分区树（${categoriesError}），已自动降级为手动输入分区 ID`
                : '当前无可用账号分区列表，已降级为手动输入分区 ID（例如 65 为网络游戏）'}
            </p>
          </div>
        )}
      </div>

      {/* 稿件类型与转载来源 */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div>
          {renderLabel('稿件类型', 'copyright')}
          <div className="flex gap-3 pt-1">
            {([
              { value: 2 as const, label: '转载 (2)' },
              { value: 1 as const, label: '自制 (1)' },
            ]).map((opt) => (
              <label
                key={opt.value}
                className="inline-flex cursor-pointer items-center gap-1.5 text-sm text-slate-700"
              >
                <input
                  type="radio"
                  checked={effective.copyright === opt.value}
                  onChange={() => patchField('copyright', opt.value)}
                  className="accent-indigo-600"
                />
                {opt.label}
              </label>
            ))}
          </div>
        </div>

        {effective.copyright === 2 && (
          <div>
            {renderLabel('转载来源', 'source')}
            <input
              type="text"
              value={effective.source ?? ''}
              onChange={(e) => patchField('source', e.target.value)}
              placeholder="{platform}直播"
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none"
            />
          </div>
        )}
      </div>

      {/* 标签输入与推荐标签 */}
      <div>
        <div className="mb-1 flex items-center justify-between gap-2">
          {renderLabel('投稿标签', 'tags', `${currentTags.length}/${MAX_TAG_COUNT}`)}
          {onRecommendTags && (
            <button
              type="button"
              disabled={loadingTags}
              onClick={handleFetchRecommendTags}
              className="inline-flex items-center gap-1 rounded-md border border-indigo-200 bg-indigo-50 px-2.5 py-1 text-xs font-medium text-indigo-700 hover:bg-indigo-100 disabled:opacity-50"
            >
              <Sparkles className="h-3.5 w-3.5" />
              {loadingTags ? '拉取中...' : '拉取推荐标签'}
            </button>
          )}
        </div>
        <div className="rounded-lg border border-slate-300 bg-white p-2">
          <div className="mb-2 flex flex-wrap gap-1.5">
            {currentTags.map((tag) => (
              <span
                key={tag}
                className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700"
              >
                {tag}
                <button
                  type="button"
                  aria-label={`移除标签 ${tag}`}
                  onClick={() => handleRemoveTag(tag)}
                  className="text-slate-400 hover:text-rose-600"
                >
                  <X className="h-3 w-3" />
                </button>
              </span>
            ))}
          </div>
          <div className="flex gap-2">
            <input
              type="text"
              value={tagInput}
              onChange={(e) => setTagInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ',') {
                  e.preventDefault()
                  handleAddTags(tagInput)
                }
              }}
              placeholder="输入标签后按回车添加（逗号分隔，最多 12 个，单标签 ≤ 20 字）"
              className="flex-1 text-sm focus:outline-none"
            />
            <button
              type="button"
              onClick={() => handleAddTags(tagInput)}
              className="rounded bg-slate-800 px-2.5 py-1 text-xs text-white hover:bg-slate-700"
            >
              添加
            </button>
          </div>
        </div>
        {(tagError || tagsValidationError) && (
          <p className="mt-1 text-xs text-rose-600">{tagError || tagsValidationError}</p>
        )}
      </div>

      {/* 简介模板 */}
      <div>
        {renderLabel('稿件简介模板', 'desc')}
        <textarea
          rows={2}
          value={effective.desc ?? ''}
          onChange={(e) => patchField('desc', e.target.value)}
          placeholder="{display_name}的直播回放"
          className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none"
        />
        <p className="mt-1 text-xs text-slate-500">
          简介预览：<span className="text-slate-700">{renderedDesc || '（空）'}</span>
        </p>
      </div>

      {/* 封面设置 */}
      <div>
        {renderLabel('投稿封面', 'cover', '留空使用 B 站自动截帧')}
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={effective.cover ?? ''}
            onChange={(e) => patchField('cover', e.target.value || null)}
            className="min-w-48 flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none"
          >
            <option value="">不指定（B 站自动截帧）</option>
            {covers.map((c) => (
              <option key={c.path} value={c.path}>
                {c.filename}
              </option>
            ))}
            {effective.cover && !matchedCover && (
              <option value={effective.cover}>自定义路径：{effective.cover}</option>
            )}
          </select>
          {onUploadCover && (
            <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50">
              <ImagePlus className="h-4 w-4" />
              {uploadingCover ? '上传中...' : '上传封面'}
              <input
                type="file"
                accept=".jpg,.jpeg,.png,.webp"
                className="hidden"
                disabled={uploadingCover}
                onChange={(e) => {
                  const file = e.target.files?.[0]
                  if (file) void handleCoverFile(file)
                  e.target.value = ''
                }}
              />
            </label>
          )}
        </div>
        {matchedCover && (
          <img
            src={matchedCover.preview_url}
            alt="封面预览"
            className="mt-2 h-24 rounded-lg border border-slate-200 object-cover"
          />
        )}
      </div>

      {/* 房间模式下的仅自己可见开关 */}
      {isRoom && onChangeOnlySelf && (
        <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
          <label className="flex cursor-pointer items-center justify-between gap-2">
            <div>
              <div className="text-sm font-medium text-slate-800">仅自己可见（私密存档）</div>
              <div className="text-xs text-slate-500">
                开启后将作为私密稿件独立追更，不会自动加入 B 站合集。
              </div>
            </div>
            <input
              type="checkbox"
              checked={isOnlySelf}
              onChange={(e) => onChangeOnlySelf(e.target.checked)}
              className="h-4 w-4 accent-indigo-600"
            />
          </label>
        </div>
      )}

      {/* 折叠更多设置（参考 biliup TemplateFields） */}
      <div className="rounded-lg border border-slate-200">
        <button
          type="button"
          onClick={() => setShowAdvanced((v) => !v)}
          className="flex w-full items-center justify-between px-3 py-2.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          <span>更多设置（提交通道、分 P 上限、延时发布、音质与互动控制）</span>
          {showAdvanced ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
        </button>

        {showAdvanced && (
          <div className="space-y-4 border-t border-slate-200 p-4">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
              <div>
                {renderLabel('单稿件最大分 P 上限', 'max_parts_per_video')}
                <input
                  type="number"
                  min={1}
                  max={200}
                  value={effective.max_parts_per_video ?? 195}
                  onChange={(e) =>
                    patchField(
                      'max_parts_per_video',
                      Math.min(200, Math.max(1, Number(e.target.value) || 195)),
                    )
                  }
                  className="w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
                />
              </div>

              <div>
                {renderLabel('提交通道', 'submit')}
                <select
                  aria-label="提交通道"
                  value={effective.submit ?? ''}
                  onChange={(e) =>
                    patchField('submit', (e.target.value || null) as SubmitMode | null)
                  }
                  className="w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
                >
                  <option value="">自动（跟随 biliup 默认）</option>
                  <option value="app">app（支持互动控制）</option>
                  <option value="web">web</option>
                  <option value="b-cut-android">b-cut-android</option>
                </select>
              </div>

              <div>
                {renderLabel('新版分区 ID（可选）', 'tid_v2')}
                <input
                  type="number"
                  min={1}
                  value={effective.tid_v2 ?? ''}
                  onChange={(e) =>
                    patchField('tid_v2', e.target.value ? Number(e.target.value) : null)
                  }
                  placeholder="留空不传"
                  className="w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div>
                {renderLabel('粉丝动态模板（可选）', 'dynamic')}
                <input
                  type="text"
                  value={effective.dynamic ?? ''}
                  onChange={(e) => patchField('dynamic', e.target.value)}
                  placeholder="留空不发自定义动态文案"
                  className="w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
                />
              </div>

              <div>
                {renderLabel('定时延迟发布（小时，≥4 小时）', 'dtime_seconds')}
                <input
                  type="number"
                  min={4}
                  max={360}
                  step={1}
                  aria-label="定时延迟发布小时"
                  value={dtimeHours ?? ''}
                  onChange={(e) => {
                    if (!e.target.value) {
                      patchField('dtime_seconds', null)
                      return
                    }
                    const h = Number(e.target.value)
                    patchField('dtime_seconds', Math.round(h * 3600))
                  }}
                  placeholder="留空立即发布"
                  className="w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
                />
                {dtimeError && <p className="mt-1 text-xs text-rose-600">{dtimeError}</p>}
              </div>
            </div>

            {/* 音频与权益开关 */}
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <label className="flex items-center gap-2 text-sm text-slate-700">
                <input
                  type="checkbox"
                  disabled={effective.copyright !== 1}
                  checked={Boolean(effective.no_reprint)}
                  onChange={(e) => patchField('no_reprint', e.target.checked)}
                  className="accent-indigo-600"
                />
                <span className={effective.copyright !== 1 ? 'text-slate-400' : ''}>
                  自制禁止转载
                </span>
              </label>
              <label className="flex items-center gap-2 text-sm text-slate-700">
                <input
                  type="checkbox"
                  checked={Boolean(effective.dolby)}
                  onChange={(e) => patchField('dolby', e.target.checked)}
                  className="accent-indigo-600"
                />
                杜比音效
              </label>
              <label className="flex items-center gap-2 text-sm text-slate-700">
                <input
                  type="checkbox"
                  checked={Boolean(effective.lossless_music)}
                  onChange={(e) => patchField('lossless_music', e.target.checked)}
                  className="accent-indigo-600"
                />
                Hi-Res 无损
              </label>
              <label className="flex items-center gap-2 text-sm text-slate-700">
                <input
                  type="checkbox"
                  checked={Boolean(effective.charging_pay)}
                  onChange={(e) => patchField('charging_pay', e.target.checked)}
                  className="accent-indigo-600"
                />
                开启充电面板
              </label>
            </div>

            {/* 互动控制（仅 app 通道生效） */}
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
              <div className="mb-2 flex items-center justify-between">
                <span className="text-xs font-semibold text-slate-700">
                  互动控制（仅在 app 提交通道下生效）
                </span>
                {interactionNeedsApp && (
                  <button
                    type="button"
                    onClick={() => patchField('submit', 'app')}
                    className="rounded bg-amber-600 px-2 py-0.5 text-xs text-white hover:bg-amber-700"
                  >
                    一键切换为 app 通道
                  </button>
                )}
              </div>
              <div className="flex flex-wrap gap-4">
                <label className="flex items-center gap-2 text-sm text-slate-700">
                  <input
                    type="checkbox"
                    checked={Boolean(effective.up_selection_reply)}
                    onChange={(e) => patchField('up_selection_reply', e.target.checked)}
                    className="accent-indigo-600"
                  />
                  开启精选评论
                </label>
                <label className="flex items-center gap-2 text-sm text-slate-700">
                  <input
                    type="checkbox"
                    checked={Boolean(effective.up_close_reply)}
                    onChange={(e) => patchField('up_close_reply', e.target.checked)}
                    className="accent-indigo-600"
                  />
                  关闭评论区
                </label>
                <label className="flex items-center gap-2 text-sm text-slate-700">
                  <input
                    type="checkbox"
                    checked={Boolean(effective.up_close_danmu)}
                    onChange={(e) => patchField('up_close_danmu', e.target.checked)}
                    className="accent-indigo-600"
                  />
                  关闭弹幕
                </label>
              </div>
              {interactionNeedsApp && (
                <p className="mt-2 text-xs text-amber-700">
                  提示：当前提交通道不是 app，上传时将自动忽略上述互动开关；请切换为 app 通道以生效。
                </p>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
