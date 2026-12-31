import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import { SubmissionFormFields } from './SubmissionFormFields'
import type { SubmissionFieldValues } from '../utils/submission-helpers'
import { renderTemplatePreview, validateDtimeHours, validateTags } from '../utils/submission-helpers'

const GLOBAL_DEFAULTS: SubmissionFieldValues = {
  title_template: '{display_name}的直播回放_{date}',
  tid: 65,
  tid_v2: null,
  copyright: 2,
  tags: ['直播回放'],
  source: '{platform}直播',
  desc: '{display_name}的直播回放',
  dynamic: '',
  cover: null,
  dtime_seconds: null,
  no_reprint: false,
  dolby: false,
  lossless_music: false,
  charging_pay: false,
  up_selection_reply: false,
  up_close_reply: false,
  up_close_danmu: false,
  max_parts_per_video: 195,
  submit: null,
}

const EMPTY_ROOM_OVERRIDES: SubmissionFieldValues = {
  title_template: null,
  tid: null,
  tid_v2: null,
  copyright: null,
  tags: null,
  source: null,
  desc: null,
  dynamic: null,
  cover: null,
  dtime_seconds: null,
  no_reprint: null,
  dolby: null,
  lossless_music: null,
  charging_pay: null,
  up_selection_reply: null,
  up_close_reply: null,
  up_close_danmu: null,
  max_parts_per_video: null,
  submit: null,
}

describe('投稿参数辅助函数与表单组件', () => {
  it('正确渲染模板预览并校验标签与定时延迟约束', () => {
    expect(
      renderTemplatePreview('{platform}-{display_name}_{date}', {
        platform: '抖音',
        alias: 'A',
        display_name: '主播A',
        date: '261230',
      }),
    ).toBe('抖音-主播A_261230')

    expect(validateTags([])).toContain('至少')
    expect(validateTags(Array.from({ length: 13 }, (_, i) => `t${i}`))).toContain('12')
    expect(validateTags(['超过二十个字的超长标签内容测试一二三四五六七八九'])).toContain('20')
    expect(validateTags(['直播回放', '游戏'])).toBeNull()

    expect(validateDtimeHours(2)).toContain('4 小时')
    expect(validateDtimeHours(400)).toContain('15 天')
    expect(validateDtimeHours(6)).toBeNull()
  })

  it('无分区树时自动降级数字 ID 输入，并支持房间覆写与恢复继承', () => {
    function Wrapper() {
      const [vals, setVals] = useState<SubmissionFieldValues>(EMPTY_ROOM_OVERRIDES)
      return (
        <SubmissionFormFields
          mode="room"
          values={vals}
          globalDefaults={GLOBAL_DEFAULTS}
          onChange={setVals}
          previewContext={{ platform: '抖音', alias: '测试号', display_name: '测试主播', date: '261230' }}
          categoriesTree={[]}
          categoriesError="未登录"
          covers={[]}
        />
      )
    }

    render(<Wrapper />)
    expect(screen.getByText(/已自动降级为手动输入分区 ID/)).toBeInTheDocument()
    expect(screen.getByText('测试主播的直播回放_261230')).toBeInTheDocument()

    // 覆写标题后应出现“已覆写”与“恢复继承”按钮
    const titleInput = screen.getByDisplayValue('{display_name}的直播回放_{date}')
    fireEvent.change(titleInput, { target: { value: '自定义标题_{date}' } })
    expect(screen.getByText('已覆写')).toBeInTheDocument()
    expect(screen.getByText('自定义标题_261230')).toBeInTheDocument()

    fireEvent.click(screen.getByText('恢复继承'))
    expect(screen.getByText('测试主播的直播回放_261230')).toBeInTheDocument()
  })

  it('展开更多设置开启互动项时，非 app 通道给出联控提示且可一键切换', () => {
    function Wrapper() {
      const [vals, setVals] = useState<SubmissionFieldValues>(GLOBAL_DEFAULTS)
      return (
        <SubmissionFormFields
          mode="global"
          values={vals}
          onChange={setVals}
          previewContext={{ platform: '抖音', alias: 'A', display_name: '主播A', date: '261230' }}
          categoriesTree={[
            {
              id: 4,
              name: '游戏',
              children: [{ id: 65, name: '网络游戏', desc: '', parent_id: 4, parent_name: '游戏' }],
            },
          ]}
          covers={[]}
        />
      )
    }

    render(<Wrapper />)
    fireEvent.click(screen.getByText(/更多设置/))
    fireEvent.click(screen.getByLabelText('关闭弹幕'))
    expect(screen.getByText(/当前提交通道不是 app/)).toBeInTheDocument()

    fireEvent.click(screen.getByText('一键切换为 app 通道'))
    expect(screen.queryByText(/当前提交通道不是 app/)).not.toBeInTheDocument()
  })
})
