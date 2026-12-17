<template>
  <el-dialog v-model="visible" :title="isHistory ? '下载记录' : '下载日志'" width="min(580px, 94vw)"
    append-to-body :close-on-click-modal="false" @close="stop">
    <div class="export-body">
      <template v-if="!isHistory">
        <p>按上次查询成功的条件导出全部结果，无需加载更多。</p>
        <dl>
          <dt>数据源</dt><dd>{{ sourceName }} · {{ criteria.index }}</dd>
          <dt>时间范围</dt><dd>{{ criteria.from || '不限' }} 至 {{ criteria.to || '不限' }}</dd>
          <dt>主机 IP</dt><dd>{{ criteria.hosts.join('、') || '全部' }}</dd>
          <dt>服务</dt><dd>{{ criteria.services.join('、') || '全部' }}</dd>
          <dt>级别</dt><dd>{{ context ? '全部' : criteria.level || '全部' }}</dd>
          <dt>关键字</dt><dd>{{ context || !criteria.keyword ? '不限' : `${modeLabel} · ${criteria.keyword}` }}</dd>
        </dl>
        <el-form label-width="82px" label-position="left">
          <el-form-item label="下载范围">
            <el-radio-group v-model="scope" @change="preview" :disabled="starting">
              <el-radio label="matched">当前查询条件</el-radio>
              <el-radio label="context" :disabled="!criteria.level && !criteria.keyword">完整上下文</el-radio>
            </el-radio-group>
          </el-form-item>
          <p v-if="context" class="notice">已取消级别和关键字限制，保留原时间范围、主机和服务。</p>
          <el-form-item label="文件格式">
            <el-radio-group v-model="format" :disabled="starting">
              <el-radio label="log">LOG</el-radio><el-radio label="zip">ZIP 压缩包</el-radio>
            </el-radio-group>
          </el-form-item>
          <el-form-item label="时间顺序">
            <el-radio-group v-model="order" :disabled="starting">
              <el-radio label="asc">从早到晚</el-radio><el-radio label="desc">从晚到早</el-radio>
            </el-radio-group>
          </el-form-item>
        </el-form>
        <div class="estimate">预计导出 <strong>{{ count === null ? '统计中…' : count.toLocaleString() + ' 条' }}</strong></div>
        <p>实际数量以任务开始时的数据为准。文件生成后保留 24 小时。</p>
      </template>
      <template v-else>
        <p>{{ sourceName }} · 最近 20 个任务，文件生成后保留 24 小时。关闭弹窗后任务会继续执行。</p>
        <el-empty v-if="!jobs.length && !error" :description="refreshing ? '正在读取…' : '暂无下载记录'" :image-size="70" />
        <div v-for="job in jobs" :key="job.id" class="job">
          <div class="line"><b>{{ job.filename }}</b>
            <el-button v-if="job.state === 'ready'" type="primary" size="small" :loading="saving === job.id"
              :disabled="!!saving" @click="download(job)">保存文件</el-button>
          </div>
          <p>{{ new Date(job.updated * 1000).toLocaleString() }} · {{ states[job.state] }} · {{ job.done.toLocaleString() }}<template v-if="job.total !== null"> / {{ job.total.toLocaleString() }}</template> 条</p>
          <el-progress v-if="job.state === 'running'" :percentage="job.total ? Math.min(99, Math.floor(job.done * 100 / job.total)) : 0" />
          <p class="error" v-if="job.error">{{ job.error }}</p>
        </div>
      </template>
      <p v-if="error" class="error">{{ error }} <el-button link type="primary" @click="isHistory ? refresh() : preview()">重试</el-button></p>
    </div>
    <template #footer>
      <el-button @click="visible = false">{{ isHistory ? '关闭' : '取消' }}</el-button>
      <el-button v-if="!isHistory" type="primary" :loading="starting" :disabled="!count || !!error" @click="start">开始导出</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onDeactivated, ref } from 'vue';
import { ElMessage } from 'element-plus';
import { logExport, saveExport, type ExportJob, type SearchCriteria } from './api';

const props = defineProps<{ sources: { id: number; name: string }[] }>();
const visible = ref(false);
const isHistory = ref(false);
const source = ref(0);
const sourceName = computed(() => props.sources.find(s => s.id === source.value)?.name);
const criteria = ref<SearchCriteria>({} as SearchCriteria);
const modeLabel = computed(() => criteria.value.mode === 'advanced' ? '高级检索' : criteria.value.mode === 'fulltext' ? '全文检索' : '短语匹配');
const scope = ref('matched');
const context = computed(() => scope.value === 'context');
const format = ref('log');
const order = ref('asc');
const count = ref<number | null>(null);
const starting = ref(false);
const refreshing = ref(false);
const saving = ref('');
const error = ref('');
const jobs = ref<ExportJob[]>([]);
const states = { queued: '排队中', running: '正在导出', ready: '已完成', failed: '导出失败' };
let timer: number | undefined;
let sequence = 0;
let matchedCount: number | null = null;

function stop() {
  ++sequence;
  window.clearTimeout(timer);
  starting.value = false;
}
onBeforeUnmount(stop);
onDeactivated(() => { visible.value = false; stop(); });

function open(snapshot: SearchCriteria, total: number, exact: boolean) {
  stop();
  source.value = snapshot.source;
  criteria.value = snapshot;
  matchedCount = exact ? total : null;
  scope.value = 'matched';
  isHistory.value = false;
  visible.value = true;
  preview();
}
function history(id: number | null) {
  if (!id) return;
  stop();
  source.value = id;
  jobs.value = [];
  isHistory.value = true;
  visible.value = true;
  refresh();
}
function options(action: string) {
  const { mode, source: _, ...filters } = criteria.value;
  return { ...filters, search_mode: mode, action, order: order.value, scope: scope.value, format: format.value };
}
async function preview() {
  const ticket = ++sequence;
  error.value = '';
  count.value = context.value ? null : matchedCount;
  if (count.value !== null) return;
  try {
    const data = await logExport(source.value, options('preview'));
    if (ticket === sequence) count.value = data.total;
  } catch (e: any) {
    if (ticket === sequence) error.value = e.message || '统计失败';
  }
}
async function start() {
  if (starting.value || !count.value) return;
  starting.value = true;
  const ticket = ++sequence;
  try {
    await logExport(source.value, options('start'));
    if (ticket === sequence) history(source.value);
  } catch (e: any) {
    if (ticket === sequence) error.value = e.message || '提交失败，请查看下载记录';
  } finally {
    if (ticket === sequence) starting.value = false;
  }
}
async function refresh() {
  const ticket = ++sequence;
  refreshing.value = true;
  error.value = '';
  try {
    const rows: ExportJob[] = await logExport(source.value, { action: 'recent' });
    if (ticket !== sequence) return;
    jobs.value = rows;
    if (rows.some(j => ['queued', 'running'].includes(j.state))) timer = window.setTimeout(refresh, 2500);
  } catch (e: any) {
    if (ticket === sequence) error.value = e.message || '读取任务失败';
  } finally {
    if (ticket === sequence) refreshing.value = false;
  }
}
async function download(job: ExportJob) {
  saving.value = job.id;
  try {
    await saveExport(source.value, job);
  } catch (e: any) {
    if (e.name !== 'AbortError') ElMessage.error(e.message || '下载失败');
  } finally {
    saving.value = '';
  }
}
defineExpose({ open, history });
</script>

<style scoped>
.export-body { line-height: 1.6; overflow-wrap: anywhere; }
p { margin: 4px 0; font-size: 13px; color: var(--el-text-color-regular); }
dl { display: grid; grid-template-columns: 82px 1fr; gap: 5px; padding: 14px 16px; border-radius: 6px; background: var(--el-fill-color-light); }
dt { color: var(--el-text-color-secondary); }
dd { margin: 0; }
.el-form-item { margin-bottom: 6px; }
.notice { color: var(--el-color-warning-dark-2); margin-bottom: 10px; }
.estimate { padding-top: 12px; border-top: 1px solid var(--el-border-color-lighter); }
strong { color: var(--el-color-primary); font-size: 17px; }
.job { padding: 12px 0; border-bottom: 1px solid var(--el-border-color-lighter); }
.line { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.error { color: var(--el-color-danger); }
</style>
