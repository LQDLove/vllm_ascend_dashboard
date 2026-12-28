import { queryOptions } from '@tanstack/react-query'
import api from '../../services/api'

export type Cell = string | number | boolean | null
export type SummaryRow = Record<string, Cell>

export function summaryQuery(source: string) {
  return queryOptions({
    queryKey: ['community', source],
    queryFn: async ({ signal }) => (await api.get<SummaryRow[]>(`/community/${source}`, { signal })).data,
    staleTime: 60_000,
    retry: false,
  })
}

type Format = 'time' | 'ratio' | 'percent' | 'pr' | 'issue' | 'run' | 'status' | 'seconds' | 'scope'
export type Field = [key: string, title: string, format?: Format]
type Report = { scope: string; fields: Field[] }

const pr: Field = ['pr_number', 'PR', 'pr']
const title: Field = ['title', '标题']
const author: Field = ['author', '作者']
const base: Field = ['base_branch', '目标分支']
const branch: Field = ['branch', '分支']
const hardware: Field = ['hardware', '硬件']
const name: Field = ['name', '用例名称']
const state: Field = ['state', '状态', 'status']
const updated: Field = ['updated_at', '更新时间', 'time']
const workflow: Field = ['workflow_name', 'Workflow']
const category: Field = ['category', '分类']
const snapshot: Field = ['snapshot_date', '快照日期']
const health: Field = ['health_score', '健康评分']

// 仅这些列参与渲染、搜索与排序，不遍历服务端返回的任意字段。
export const reports: Record<string, Report> = {
  project: {
    scope: 'vLLM Ascend 最近合入的 100 条 PR',
    fields: [pr, title, author, base, ['merged_at', '合入时间', 'time']],
  },
  'pull-requests': {
    scope: 'vLLM Ascend 最近更新的 200 条 PR',
    fields: [pr, title, author, base, state, ['is_draft', '草稿'], ['pipeline_stage', '阶段'],
      ['ci_status', 'CI 状态', 'status'], updated],
  },
  contributors: {
    scope: '近 30 天创建 PR 的贡献者，按提交数量展示前 100 位',
    fields: [author, ['pr_count', '创建 PR'], ['merged_count', '已合入'], ['open_count', '开放中']],
  },
  issues: {
    scope: 'vLLM Ascend 最近更新的 100 条公开 Issue',
    fields: [['number', 'Issue', 'issue'], title, author, state, ['comments', '评论'], updated],
  },
  'ci-report': {
    scope: '近 7 天按首次触发日期汇总的运行次数（北京时间），最多 500 组',
    fields: [['date', '日期'], branch, workflow, category, ['total', '总计'], ['completed', '已结束'],
      ['success', '成功'], ['failure', '失败'], ['cancelled', '取消']],
  },
  'ci-workflows': {
    scope: '最近开始的 500 次公开运行',
    fields: [['run_id', 'Run ID', 'run'], workflow, branch, category, pr, hardware,
      ['status', '状态', 'status'], ['conclusion', '结果', 'status'],
      ['started_at', '开始时间', 'time'], ['duration_seconds', '耗时', 'seconds']],
  },
  'ci-nightly': {
    scope: '按分支、硬件与名称排列，最多展示 2,000 条',
    fields: [name, branch, hardware, ['section', '分组'], ['node_size', '节点数']],
  },
  'daily-cases': {
    scope: '正式用例及累计运行结果，最多展示 2,000 条',
    fields: [name, branch, hardware, ['test_type', '类型'], ['enabled', '启用'],
      ['success_count', '成功'], ['failure_count', '失败']],
  },
  tests: {
    scope: '最近 200 条测试套件快照',
    fields: [snapshot, ['suite_name', '套件'], ['test_type', '类型'], hardware, ['card_count', '卡数'],
      ['total_cases', '总计'], ['passed_cases', '通过'], ['failed_cases', '失败'], ['skipped_cases', '跳过'],
      ['flaky_cases', '不稳定'], ['pass_rate', '通过率', 'ratio'], health],
  },
  models: {
    scope: '已启用模型的最新验证结果，最多展示 200 个模型',
    fields: [['model_name', '模型'], ['series', '系列'], ['status', '结果', 'status'],
      ['accuracy', '精度', 'ratio'], ['throughput', '吞吐量 (tok/s)'],
      ['first_token_latency', '首 Token 延迟 (ms)'], ['created_at', '验证时间', 'time']],
  },
  'upstream-tests': {
    scope: '最近 30 份快照的周度和版本测试结果',
    fields: [['fetched_at', '采集时间', 'time'], ['scope', '范围', 'scope'], ['version_name', '版本'],
      ['total', '总计'], ['passed', '通过'], ['failed', '失败'], ['skipped', '跳过'], ['unknown', '未知']],
  },
  'code-health': {
    scope: 'vLLM Ascend 最近 90 条完整快照',
    fields: [snapshot, branch, ['total_loc', '代码行'], ['total_files', '文件数'], ['total_functions', '函数数'],
      ['cc_per_method', '平均圈复杂度'], ['dup_ratio', '重复率', 'percent'], health],
  },
}
