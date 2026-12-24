<template>
  <div class="log-search">
    <!-- 筛选栏 -->
    <div class="log-filter">
      <el-select v-model="sourceId" placeholder="选择 ES 数据源" style="width: 200px" @change="onSourceChange">
        <el-option v-for="s in sources" :key="s.id" :label="s.name" :value="s.id" />
      </el-select>

      <el-select
        v-model="indexPattern"
        placeholder="索引模式"
        filterable
        allow-create
        default-first-option
        clearable
        :loading="indexLoading"
        :disabled="indexLoading"
        style="width: 340px"
        @change="onIndexChange"
      >
        <el-option v-for="idx in indices" :key="idx.pattern" :label="idx.pattern" :value="idx.pattern">
          <span style="float: left">{{ idx.pattern }}</span>
          <span style="float: right; color: #909399; font-size: 12px; margin-left: 20px">
            {{ idx.count ? idx.count + ' 索引 · ' + fmtDocs(idx.docs) + ' · ' + fmtSize(idx.size) : idx.current ? '数据源配置' : '暂无索引' }}
          </span>
        </el-option>
      </el-select>
      <el-button :loading="indexLoading" @click="loadIndices">刷新索引</el-button>

      <el-date-picker
        v-model="timeRange"
        type="datetimerange"
        range-separator="至"
        start-placeholder="开始时间"
        end-placeholder="结束时间"
        value-format="YYYY-MM-DD HH:mm:ss"
        :shortcuts="shortcuts"
        style="width: 360px"
      />
      <el-select
        v-model="hosts"
        multiple
        collapse-tags
        collapse-tags-tooltip
        filterable
        clearable
        :loading="facetLoading"
        placeholder="主机 IP"
        style="width: 200px"
      >
        <el-option v-for="h in hostOptions" :key="h.value" :label="`${h.value} (${h.count})`" :value="h.value" />
      </el-select>
      <el-select
        v-model="services"
        multiple
        collapse-tags
        collapse-tags-tooltip
        filterable
        clearable
        :loading="facetLoading"
        placeholder="服务"
        style="width: 200px"
      >
        <el-option v-for="s in serviceOptions" :key="s.value" :label="`${s.value} (${s.count})`" :value="s.value" />
      </el-select>
      <el-select v-model="level" placeholder="级别" clearable style="width: 120px">
        <el-option v-for="l in levels" :key="l" :label="l" :value="l" />
      </el-select>
      <el-select v-model="searchMode" style="width: 148px" aria-label="关键字检索模式">
        <el-option label="短语匹配" value="phrase" />
        <el-option label="全文检索" value="fulltext" />
        <el-option label="高级检索" value="advanced" />
      </el-select>
      <el-input
        v-model="keyword"
        :placeholder="searchMode === 'advanced' ? 'ES 查询语法' : '关键字（仅检索正文）'"
        clearable
        style="width: 240px"
        @keyup.enter="doSearch"
      />
      <el-button type="primary" :loading="loading" :disabled="checkingFilters" @click="doSearch">查询</el-button>
      <el-button v-auth="'logSearch:Export'" type="primary" plain :disabled="!searched || !logs.length || loading || appliedSearch.source !== sourceId"
        @click="exportDialog?.open(appliedSearch, total, totalExact)">下载日志</el-button>
      <el-button v-auth="'logSearch:Export'" link type="primary" :disabled="!sourceId"
        @click="exportDialog?.history(sourceId)">下载记录</el-button>
    </div>

    <LogExportDialog ref="exportDialog" :sources="sources" />
    <!-- 筛选项获取失败 / 字段类型不对时的提示（不阻断查询） -->
    <div v-if="facetNotes.length" class="facet-note">⚠ {{ facetNotes.join('；') }}</div>

    <!-- 结果 -->
    <div class="log-result">
      <div class="log-meta">
        <template v-if="searched">
          <span>已显示 {{ logs.length }} 条 / 共 {{ totalExact ? total : '≥ ' + total }} 条</span>
          <span v-if="appliedSearch.keyword" class="search-meta">
            · {{ searchModeLabel(appliedSearch.mode) }}：<code>{{ appliedSearch.keyword }}</code>
          </span>
          <span v-if="!totalExact" class="cap-tip">已达 ES 统计上限，实际更多（缩小时间范围可看准）</span>
          <span v-if="activeIndex"> · 索引 <code>{{ activeIndex }}</code></span>
          <span v-if="limited && hasMore" class="cap-tip">日志较大，已分批返回，可继续加载</span>
        </template>
        <span v-else>请选择数据源与索引模式后查询</span>
      </div>
      <el-empty v-if="searched && !logs.length" description="无匹配日志" :image-size="100" />
      <div v-else class="log-list">
        <div
          v-for="row in rows"
          :key="row.i"
          class="log-item"
          :class="rowLevelClass(row.log.level)"
        >
          <span class="log-time">{{ row.log.timestamp || '-' }}</span>
          <el-tag :type="levelTag(row.log.level)" size="small" effect="light">{{ row.log.level || '-' }}</el-tag>
          <div class="log-body">
            <div v-if="row.log.oversized">
              单条日志过大，正文未在列表加载（{{ row.log.index }} / {{ row.log.id }}）
              <el-button v-auth="'logSearch:Export'" link type="primary" :disabled="loading || exporting"
                @click="exportSingle(row.log)">下载本条原文</el-button>
            </div>
            <div
              v-else
              class="log-msg"
              :class="{ 'is-long': row.long, 'is-expanded': expanded.has(row.i) }"
            >
              <template v-for="(part, partIndex) in row.parts" :key="partIndex">
                <mark v-if="part.hit" class="log-highlight">{{ part.text }}</mark>
                <template v-else>{{ part.text }}</template>
              </template>
            </div>
            <div v-if="row.long" class="log-toggle">
              <el-button link type="primary" size="small" @click="toggleExpand(row.i)">
                {{ expanded.has(row.i) ? '收起' : expandLabel(row) }}
              </el-button>
            </div>
            <div class="log-sub" :title="row.log.file || ''">
              <span v-if="row.log.host">{{ row.log.host }}</span>
              <template v-if="row.log.service"> · {{ row.log.service }}</template>
              <template v-if="row.log.env"> · {{ row.log.env }}</template>
              <template v-if="row.log.file"> · {{ shortFile(row.log.file) }}</template>
            </div>
          </div>
        </div>
      </div>
      <!-- 加载更多：ES 的 from+size 最多翻到 10000 条，到顶后提示缩小范围 -->
      <div v-if="logs.length" class="load-more">
        <el-button v-if="hasMore" :disabled="loading" :loading="loadingMore" @click="loadMore">加载更多</el-button>
        <span v-else class="load-end">
          {{ logs.length >= 10000 ? '已达 1 万条上限，请缩小时间范围或加关键字' : '已全部显示' }}
        </span>
      </div>
    </div>
  </div>
</template>

<script lang="ts">
import { computed, defineComponent, onMounted, ref } from 'vue';
import { ElMessage } from 'element-plus';
import { GetEsList, GetEsIndices, GetEsFacets, SearchLogs, logExport } from './api';

import LogExportDialog from './LogExportDialog.vue';
import type { SearchCriteria } from './api';

export default defineComponent({
  name: 'logSearch',
  components: { LogExportDialog },
  setup() {
    const exportDialog = ref<InstanceType<typeof LogExportDialog>>();
    const sources = ref<any[]>([]);
    const sourceId = ref<number | null>(null);
    const indices = ref<any[]>([]);
    const indexPattern = ref('');
    const indexLoading = ref(false);
    const activeIndex = ref('');
    const timeRange = ref<[string, string] | null>(null);
    const level = ref('');
    const keyword = ref('');
    const searchMode = ref('phrase');
    const appliedSearch = ref<SearchCriteria>({
      source: 0,
      index: '',
      keyword: '',
      mode: 'phrase',
      level: '',
      from: '',
      to: '',
      hosts: [],
      services: [],
    });
    // 主机 / 服务筛选（值取自 ES 聚合，见 loadFacets）
    const hosts = ref<string[]>([]);
    const services = ref<string[]>([]);
    const hostOptions = ref<any[]>([]);
    const serviceOptions = ref<any[]>([]);
    const facetLoading = ref(false);
    const checkingFilters = computed(() => facetLoading.value && !!(hosts.value.length || services.value.length));
    // 切换数据源、索引或查询条件时，旧请求可能比新请求更晚完成。
    let listVersion = 0;
    let selectionVersion = 0;
    let queryVersion = 0;
    const facetNotes = ref<string[]>([]);
    const loading = ref(false);
    // 分页状态（2026-11-30 加「加载更多」）
    const loadingMore = ref(false);
    const hasMore = ref(false);
    const limited = ref(false);
    const exporting = ref(false);
    const INITIAL_SIZE = 500;
    const MORE_SIZE = 1000;
    let nextSize = MORE_SIZE;
    // ES 的 from+size 默认只允许翻到 10000 条（index.max_result_window）
    const ES_MAX_WINDOW = 10000;
    const searched = ref(false);
    const total = ref(0);
    const totalExact = ref(true);
    const logs = ref<any[]>([]);
    // 长日志折叠：超过阈值默认只显示 6 行，点「展开全文」看完整内容（2026-12-16）
    const MAX_COLLAPSE_LINES = 6;
    const MAX_COLLAPSE_CHARS = 400;
    // 已展开的行下标（用新 Set 替换触发响应式，避免依赖 reactive(Set) 的变更通知）
    const expanded = ref<Set<number>>(new Set());

    const levels = ['critical', 'error', 'warning', 'info', 'debug'];
    const shortcuts = [
      { text: '最近15分钟', value: () => { const e = new Date(); const s = new Date(e.getTime() - 15 * 60 * 1000); return [s, e]; } },
      { text: '最近1小时', value: () => { const e = new Date(); const s = new Date(e.getTime() - 60 * 60 * 1000); return [s, e]; } },
      { text: '最近1天', value: () => { const e = new Date(); const s = new Date(e.getTime() - 24 * 60 * 60 * 1000); return [s, e]; } },
    ];

    const levelTag = (lv: string) => {
      const m: any = { critical: 'danger', error: 'danger', warning: 'warning', info: 'info', debug: 'info' };
      // ES 返回的 level 可能是大写（ERROR / WARN），统一小写再匹配
      return m[String(lv || '').toLowerCase()] || 'info';
    };

    /** error / critical 整行加淡红底 + 左侧红条，长列表里一眼定位（fatal 是部分索引的原始写法） */
    const rowLevelClass = (lv: string) => {
      const v = String(lv || '').toLowerCase();
      return v === 'error' || v === 'critical' || v === 'fatal' ? 'is-error' : '';
    };

    /**
     * 列表渲染用的行视图：一次性算好行数 / 字符数 / 是否超长。
     * ★ 不要写进模板每次重渲染现算（5000 条 × split 会拖慢展开/收起），
     *   也不要按行拆成 DOM 节点（5000 条 × 几十行 = 几十万节点，页面会卡死），
     *   全文只在同一个文本节点里，折叠纯靠 CSS max-height。
     */
    const rows = computed(() =>
      logs.value.map((log: any, i: number) => {
        const msg = String(log.message || '-');
        let lines = 1;
        for (let at = msg.indexOf('\n'); at >= 0; at = msg.indexOf('\n', at + 1)) lines++;
        return {
          i,
          log,
          lines,
          chars: msg.length,
          long: lines > MAX_COLLAPSE_LINES || msg.length > MAX_COLLAPSE_CHARS,
          parts: highlightParts(msg, appliedSearch.value.keyword),
        };
      }),
    );

    /** 以纯文本片段渲染命中内容，不通过 v-html 注入日志里的 HTML。 */
    const highlightParts = (text: string, term: string) => {
      if (!term) return [{ text, hit: false }];
      const escaped = term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      const matcher = new RegExp(escaped, 'gi');
      const parts = [];
      let cursor = 0;
      let match = matcher.exec(text);
      // 高频短词不能生成数百万个 DOM 节点；超出高亮预算的尾部仍以完整纯文本渲染。
      while (match && parts.length < 2000) {
        const at = match.index;
        if (at > cursor) parts.push({ text: text.slice(cursor, at), hit: false });
        parts.push({ text: match[0], hit: true });
        cursor = matcher.lastIndex;
        match = matcher.exec(text);
      }
      if (cursor < text.length) parts.push({ text: text.slice(cursor), hit: false });
      return parts.length ? parts : [{ text, hit: false }];
    };

    const searchModeLabel = (mode: string) =>
      ({ phrase: '短语匹配', fulltext: '全文检索', advanced: '高级检索' } as Record<string, string>)[mode] || '短语匹配';

    const expandLabel = (row: any) => `展开全文（共 ${row.lines} 行 / ${row.chars} 字符）`;

    const toggleExpand = (i: number) => {
      const next = new Set(expanded.value);
      if (next.has(i)) next.delete(i);
      else next.add(i);
      expanded.value = next;
    };

    /** 文档数格式化：12.5万 / 1.20亿 */
    const fmtDocs = (n: number) => {
      if (!n) return '0';
      if (n >= 100000000) return (n / 100000000).toFixed(2) + '亿';
      if (n >= 10000) return (n / 10000).toFixed(1) + '万';
      return String(n);
    };

    /** 存储占用格式化：1.2GB / 128MB */
    const fmtSize = (b: number) => {
      if (!b) return '0';
      const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
      let i = 0;
      let v = b;
      while (v >= 1024 && i < units.length - 1) {
        v /= 1024;
        i += 1;
      }
      return v.toFixed(v >= 100 || i === 0 ? 0 : 1) + units[i];
    };

    /** 日志路径只显示文件名，完整路径挂在 title 上 */
    const shortFile = (p: string) => {
      if (!p) return '';
      const i = p.lastIndexOf('/');
      return i >= 0 ? p.slice(i + 1) : p;
    };

    /** 拉取索引模式列表（滚动索引已在后端归并成通配模式） */
    const loadIndices = async () => {
      if (!sourceId.value) return;
      const version = ++listVersion;
      indexLoading.value = true;
      try {
        const res: any = await GetEsIndices(sourceId.value);
        if (version !== listVersion) return;
        if (res?.code === 2000) {
          const current = indexPattern.value;
          const custom = current && !indices.value.some((x) => x.pattern === current);
          indices.value = res.data?.list || [];
          // 刷新时保留手填或仍在列表中的选择；初始化跳过后端置顶的配置占位项。
          if (custom || (current && indices.value.some((x) => x.pattern === current))) return;
          indexPattern.value = indices.value.find((x) => x.count > 0)?.pattern || '';
          void onIndexChange();
        } else {
          ElMessage.error(res?.msg || '索引列表获取失败');
        }
      } catch (e) {
        if (version === listVersion) ElMessage.error('索引列表获取异常');
      } finally {
        if (version === listVersion) indexLoading.value = false;
      }
    };

    /**
     * 拉取当前索引下的主机 / 服务选项。
     *
     * ★ 选项来自 ES 的 terms 聚合（= 当前索引里**真实出现过**的值），
     *   既不是 CMDB 也不是写死列表 —— 否则会出现「选得到却查不到」的项。
     * ★ 拉完必须剔除「已选但新索引里不存在」的值，否则会带着失效条件去查，
     *   表现是「明明选了主机却 0 条」，而用户看不出条件已经失效。
     */
    const loadFacets = async (version: number) => {
      if (!sourceId.value || !indexPattern.value) return false;
      facetLoading.value = true;
      try {
        const res: any = await GetEsFacets(sourceId.value, indexPattern.value);
        if (version !== selectionVersion) return false;
        if (res?.code === 2000) {
          hostOptions.value = res.data?.hosts || [];
          serviceOptions.value = res.data?.services || [];
          facetNotes.value = res.data?.notes || [];
          const hs = new Set(hostOptions.value.map((x: any) => x.value));
          const ss = new Set(serviceOptions.value.map((x: any) => x.value));
          hosts.value = hosts.value.filter((v) => hs.has(v));
          services.value = services.value.filter((v) => ss.has(v));
          return true;
        }
        facetNotes.value = [res?.msg || '筛选项获取失败'];
      } catch (e) {
        if (version === selectionVersion) facetNotes.value = ['筛选项获取异常'];
      } finally {
        if (version === selectionVersion) facetLoading.value = false;
      }
      return false;
    };

    const resetFacets = () => {
      hosts.value = [];
      services.value = [];
      hostOptions.value = [];
      serviceOptions.value = [];
      facetNotes.value = [];
    };

    const resetResults = () => {
      ++selectionVersion;
      ++queryVersion;
      facetLoading.value = false;
      loading.value = false;
      loadingMore.value = false;
      hasMore.value = false;
      searched.value = false;
      logs.value = [];
      expanded.value = new Set();
      total.value = 0;
      totalExact.value = true;
      activeIndex.value = '';
    };

    const onSourceChange = async () => {
      indices.value = [];
      indexPattern.value = '';
      resetResults();
      resetFacets();
      await loadIndices();
    };

    const onIndexChange = async () => {
      resetResults();
      if (!sourceId.value || !indexPattern.value) return resetFacets();
      const version = selectionVersion;
      hostOptions.value = [];
      serviceOptions.value = [];
      facetNotes.value = [];
      // 无已选条件时日志与聚合互不依赖；有旧条件时先确认它们在新索引中仍有效。
      const facets = loadFacets(version);
      if (checkingFilters.value && (!(await facets) || version !== selectionVersion)) return;
      await doSearch();
    };

    /**
     * 取一页日志。append=true 表示「加载更多」，否则是全新查询（重置列表）。
     *
     * ★ from_offset 直接用 `logs.value.length`，**不要**另外维护一个 offset 计数器：
     *   两个数一旦不同步（比如某次请求中途失败），就会出现跳页或重复 —— 而且不报错。
     */
    const fetchLogs = async (append: boolean, criteria: SearchCriteria) => {
      const version = queryVersion;
      const pageSize = append ? Math.min(nextSize, ES_MAX_WINDOW - logs.value.length) : INITIAL_SIZE;
      const params: any = {
        compact: true,
        index: criteria.index,
        keyword: criteria.keyword,
        search_mode: criteria.mode,
        level: criteria.level,
        size: pageSize,
        from_offset: append ? logs.value.length : 0,
      };
      if (criteria.from) params.from = criteria.from;
      if (criteria.to) params.to = criteria.to;
      // 只在有选择时才带该条件：传空数组会让后端生成空 terms（等于「匹配不到任何东西」）
      if (criteria.hosts.length) params.hosts = criteria.hosts;
      if (criteria.services.length) params.services = criteria.services;
      const res: any = await SearchLogs(criteria.source, params);
      if (version !== queryVersion) return false;
      if (res?.code !== 2000) {
        ElMessage.error(res?.msg || (append ? '加载更多失败' : '查询失败'));
        return false;
      }
      const items = res.data?.logs || [];
      // 全新查询：清空上一批的展开态；「加载更多」追加在尾部，原有下标不变，展开态保留
      if (!append) expanded.value = new Set();
      logs.value = append ? logs.value.concat(items) : items;
      total.value = res.data?.total ?? 0;
      totalExact.value = res.data?.total_exact !== false;
      activeIndex.value = res.data?.index || criteria.index;
      limited.value = res.data?.limited === true;
      // 超限后按实际容量请求下一批，日志变小时逐步恢复常规批量。
      nextSize = limited.value ? Math.max(1, items.length) : Math.min(MORE_SIZE, pageSize * 2);
      hasMore.value = items.length > 0 && logs.value.length < ES_MAX_WINDOW &&
        (res.data?.has_more ?? (items.length === pageSize));
      return true;
    };

    const doSearch = async () => {
      if (checkingFilters.value) return;
      if (!sourceId.value) {
        ElMessage.warning('请先选择 ES 数据源');
        return;
      }
      if (!indexPattern.value) {
        ElMessage.warning('请先选择索引模式');
        return;
      }
      const version = ++queryVersion;
      loadingMore.value = false;
      loading.value = true;
      searched.value = false;
      logs.value = [];
      hasMore.value = false;
      const criteria: SearchCriteria = {
        source: sourceId.value,
        index: indexPattern.value,
        keyword: keyword.value.trim(),
        mode: searchMode.value,
        level: level.value,
        from: timeRange.value?.[0] || '',
        to: timeRange.value?.[1] || '',
        hosts: [...hosts.value],
        services: [...services.value],
      };
      try {
        if ((await fetchLogs(false, criteria)) && version === queryVersion) {
          appliedSearch.value = criteria;
          searched.value = true;
        }
      } catch (e) {
        if (version === queryVersion) ElMessage.error('查询异常');
      } finally {
        if (version === queryVersion) loading.value = false;
      }
    };

    const exportSingle = async (log: { id: string; index: string }) => {
      if (exporting.value || loading.value) return;
      const { source, mode, ...filters } = appliedSearch.value;
      exporting.value = true;
      try {
        await logExport(source, {
          ...filters, search_mode: mode, single_log: { index: log.index, id: log.id },
          action: 'start', scope: 'matched', format: 'log', order: 'desc',
        });
        exportDialog.value?.history(source);
      } catch (e) {
        ElMessage.error(e instanceof Error ? e.message : '提交单条日志下载失败');
      } finally {
        exporting.value = false;
      }
    };

    const loadMore = async () => {
      if (loading.value || loadingMore.value || !hasMore.value) return;
      const version = queryVersion;
      loadingMore.value = true;
      try {
        await fetchLogs(true, appliedSearch.value);
      } catch (e) {
        if (version === queryVersion) ElMessage.error('加载更多异常');
      } finally {
        if (version === queryVersion) loadingMore.value = false;
      }
    };

    onMounted(async () => {
      try {
        const res: any = await GetEsList();
        if (res?.code === 2000) {
          sources.value = res.data || [];
          if (sources.value.length) {
            sourceId.value = sources.value[0].id;
            await loadIndices();
          }
        }
      } catch (e) {
        // 静默
      }
    });

    return {
      exportDialog, sources, sourceId, indices, indexPattern, indexLoading, activeIndex,
      timeRange, level, keyword, searchMode, appliedSearch, searchModeLabel, loading, searched, total, totalExact, logs,
      rows, expanded,
      hosts, services, hostOptions, serviceOptions, facetLoading, facetNotes,
      loadingMore, hasMore, limited, exporting, exportSingle,
      levels, shortcuts, levelTag, rowLevelClass, expandLabel, toggleExpand,
      fmtDocs, fmtSize, shortFile, loadIndices, checkingFilters, onSourceChange, onIndexChange, doSearch, loadMore,
    };
  },
});
</script>

<style scoped>
.log-search {
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.log-filter {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 14px 16px;
  background: #fff;
  border-radius: 10px;
  border: 1px solid #ebeef5;
}
.facet-note {
  font-size: 12px;
  color: #e6a23c;
  background: #fdf6ec;
  border: 1px solid #faecd8;
  border-radius: 6px;
  padding: 6px 12px;
  line-height: 1.5;
}
.log-result {
  background: #fff;
  border-radius: 10px;
  border: 1px solid #ebeef5;
  padding: 14px 16px;
  min-height: 400px;
}
.log-meta {
  font-size: 13px;
  color: #909399;
  padding-bottom: 10px;
  border-bottom: 1px solid #f0f2f5;
  margin-bottom: 6px;
}
.log-meta code {
  color: #409eff;
  background: #ecf5ff;
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 12px;
}
.cap-tip {
  color: #e6a23c;
  margin-left: 6px;
  font-size: 12px;
}
.search-meta {
  margin-left: 4px;
}
.search-meta code {
  color: #409eff;
  background: #ecf5ff;
  padding: 1px 5px;
  border-radius: 4px;
}
.log-list {
  display: flex;
  flex-direction: column;
}
.load-more {
  display: flex;
  justify-content: center;
  padding: 16px 0 6px;
}
.load-end {
  font-size: 12px;
  color: #909399;
}
.log-item {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 10px 10px;
  border-bottom: 1px solid #f5f7fa;
  font-family: monospace;
}
.log-item:last-child { border-bottom: none; }
/* error 级别：左侧红条用 inset shadow，不占布局宽度，行内容不会左右错位 */
.log-item.is-error {
  background: #fff8f8;
  box-shadow: inset 3px 0 0 #f56c6c;
}
.log-time {
  font-size: 12px;
  color: #909399;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
  min-width: 150px;
}
.log-body { flex: 1; min-width: 0; }
.log-msg {
  font-size: 13px;
  color: #303133;
  /* ★ 保留日志原文的换行 / 缩进 / Tab（HTML 默认会把这些空白全折成一个空格，堆栈就糊成一段） */
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  tab-size: 2;
  line-height: 1.5;
}
.log-highlight {
  color: inherit;
  background: #fff1a8;
  border-radius: 2px;
}
/* 长日志默认折叠到 6 行：底部渐隐表示还有内容，展开后撤掉限制 */
.log-msg.is-long:not(.is-expanded) {
  max-height: calc(1.5em * 6);
  overflow: hidden;
  -webkit-mask-image: linear-gradient(180deg, #000 85%, transparent 100%);
  mask-image: linear-gradient(180deg, #000 85%, transparent 100%);
}
.log-toggle {
  margin-top: 2px;
  line-height: 1.4;
}
.log-toggle .el-button {
  padding: 0;
  height: auto;
  font-size: 12px;
}
.log-sub {
  font-size: 12px;
  color: #c0c4cc;
  margin-top: 3px;
}
</style>
