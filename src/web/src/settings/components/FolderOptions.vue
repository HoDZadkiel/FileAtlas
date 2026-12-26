<script setup lang="ts">
// 資料夾的進階設定（D53），預設收合。表單值與後端格式的轉換在 ../options.ts。
import { t } from '@/i18n'
import type { OptionsForm } from '../options'
import RuleList from './RuleList.vue'
import ScheduleFields from './ScheduleFields.vue'

defineProps<{ builtinSensitive: string[] }>()
const form = defineModel<OptionsForm>({ required: true })
</script>

<template>
  <details class="more">
    <summary>{{ t('app.folderOptions.range') }}</summary>
    <div class="stack">
      <div class="field">
        <label for="folder-exclude">{{ t('app.folderOptions.exclude') }}</label>
        <textarea id="folder-exclude" v-model="form.exclude" class="input textarea" rows="3" spellcheck="false" placeholder="**/tmp/**" aria-describedby="folder-exclude-help" />
        <span id="folder-exclude-help" class="help">{{ t('app.folderOptions.excludeHelp') }}</span>
      </div>
      <div>
        <label class="check"><input v-model="form.builtinExclude" type="checkbox" />{{ t('app.folderOptions.builtin') }}</label>
        <p class="small muted">{{ t('app.folderOptions.builtinHelp') }}</p>
      </div>
      <div class="field">
        <label for="folder-include">{{ t('app.folderOptions.include') }}</label>
        <textarea id="folder-include" v-model="form.include" class="input textarea" rows="2" spellcheck="false" placeholder="**" aria-describedby="folder-include-help" />
        <span id="folder-include-help" class="help">{{ t('app.folderOptions.includeHelp') }}</span>
      </div>
      <div class="field">
        <label for="folder-depth">{{ t('app.folderOptions.depth') }}</label>
        <input id="folder-depth" v-model="form.depth" type="number" class="input" min="0" max="1000" step="1" aria-describedby="folder-depth-help" />
        <span id="folder-depth-help" class="help">{{ t('app.folderOptions.depthHelp') }}</span>
      </div>
      <div class="field">
        <label for="folder-sensitive">{{ t('app.folderOptions.sensitive') }}</label>
        <textarea id="folder-sensitive" v-model="form.sensitive" class="input textarea" rows="2" spellcheck="false" placeholder="secrets/**" aria-describedby="folder-sensitive-help" />
        <span id="folder-sensitive-help" class="help">{{ t('app.folderOptions.sensitiveHelp', { list: builtinSensitive.join(t('app.sep.list')) }) }}</span>
      </div>
      <p class="small muted">{{ t('app.folderOptions.rangeNote') }}</p>
    </div>
  </details>

  <details class="more">
    <summary>{{ t('app.folderOptions.full') }}</summary>
    <div class="stack">
      <div>
        <label class="check"><input v-model="form.full" type="checkbox" />{{ t('app.folderOptions.fullOn') }}</label>
        <p class="small muted">{{ t('app.folderOptions.fullHelp') }}</p>
      </div>
      <ScheduleFields v-if="form.full" id="folder-full" v-model="form.fullSchedule" />
      <div class="field">
        <label for="folder-interval">{{ t('app.folderOptions.interval') }}</label>
        <input id="folder-interval" v-model="form.interval" type="number" class="input" min="0" max="8760" step="any" required aria-describedby="folder-interval-help" />
        <span id="folder-interval-help" class="help">{{ t('app.folderOptions.intervalHelp') }}</span>
      </div>
      <label class="check"><input v-model="form.limited" type="checkbox" />{{ t('app.folderOptions.window') }}</label>
      <div v-if="form.limited" class="form-grid">
        <div class="field">
          <label for="folder-from">{{ t('app.folderOptions.from') }}</label>
          <input id="folder-from" v-model="form.from" type="time" class="input" required />
        </div>
        <div class="field">
          <label for="folder-to">{{ t('app.folderOptions.to') }}</label>
          <input id="folder-to" v-model="form.to" type="time" class="input" required />
        </div>
      </div>
    </div>
  </details>

  <details class="more">
    <summary>{{ t('app.folderOptions.content') }}</summary>
    <div class="stack">
      <div>
        <label class="check"><input v-model="form.contentIndex" type="checkbox" />{{ t('app.folderOptions.contentIndex') }}</label>
        <p class="small muted">{{ t('app.folderOptions.contentIndexHelp') }}</p>
      </div>
      <div>
        <label class="check"><input v-model="form.snippet" type="checkbox" />{{ t('app.folderOptions.snippet') }}</label>
        <p class="small muted">{{ t('app.folderOptions.snippetHelp') }}</p>
      </div>
      <div v-if="form.snippet" class="field">
        <label for="folder-chars">{{ t('app.folderOptions.snippetChars') }}</label>
        <input id="folder-chars" v-model="form.snippetChars" type="number" class="input" min="1" max="2000" step="1" required />
      </div>
      <div>
        <label class="check"><input v-model="form.sha256" type="checkbox" />{{ t('app.folderOptions.sha256') }}</label>
        <p class="small muted">{{ t('app.folderOptions.sha256Help') }}</p>
      </div>
      <div class="form-grid">
        <div class="field">
          <label for="folder-hash-over">{{ t('app.folderOptions.hashOver') }}</label>
          <input id="folder-hash-over" v-model="form.hashOver" type="number" class="input" min="1" max="1048576" step="1" required aria-describedby="folder-hash-over-help" />
          <span id="folder-hash-over-help" class="help">{{ t('app.folderOptions.hashOverHelp') }}</span>
        </div>
        <div class="field">
          <label for="folder-hash-chunk">{{ t('app.folderOptions.hashChunk') }}</label>
          <input id="folder-hash-chunk" v-model="form.hashChunk" type="number" class="input" min="1" max="1024" step="1" required aria-describedby="folder-hash-chunk-help" />
          <span id="folder-hash-chunk-help" class="help">{{ t('app.folderOptions.hashChunkHelp') }}</span>
        </div>
      </div>
      <p class="small muted">{{ t('app.folderOptions.contentNote') }}</p>
    </div>
  </details>

  <details class="more">
    <summary>{{ t('app.folderOptions.keep') }}</summary>
    <div class="stack">
      <div class="field">
        <label for="folder-history">{{ t('app.folderOptions.history') }}</label>
        <input id="folder-history" v-model="form.historyDays" type="number" class="input" min="0" max="36500" step="1" required aria-describedby="folder-history-help" />
        <span id="folder-history-help" class="help">{{ t('app.folderOptions.historyHelp') }}</span>
      </div>
      <div class="field">
        <label for="folder-quarantine">{{ t('app.folderOptions.quarantine') }}</label>
        <input id="folder-quarantine" v-model="form.quarantineDays" type="number" class="input" min="1" max="36500" step="1" required aria-describedby="folder-quarantine-help" />
        <span id="folder-quarantine-help" class="help">{{ t('app.folderOptions.quarantineHelp') }}</span>
      </div>
    </div>
  </details>

  <details class="more">
    <summary>{{ t('app.folderOptions.tags') }}</summary>
    <div class="stack">
      <p class="small muted">{{ t('app.folderOptions.tagsNote') }}</p>
      <RuleList id="folder-tags" v-model="form.tags" :legend="t('app.folderOptions.tagRules')" with-tag />
    </div>
  </details>

  <details class="more">
    <summary>{{ t('app.folderOptions.safety') }}</summary>
    <div class="stack">
      <div class="form-grid">
        <div class="field">
          <label for="folder-percent">{{ t('app.folderOptions.percent') }}</label>
          <input id="folder-percent" v-model="form.deletePercent" type="number" class="input" min="0.01" max="100" step="any" required aria-describedby="folder-percent-help" />
          <span id="folder-percent-help" class="help">{{ t('app.folderOptions.percentHelp') }}</span>
        </div>
        <div class="field">
          <label for="folder-max-remove">{{ t('app.folderOptions.maxRemove') }}</label>
          <input id="folder-max-remove" v-model="form.maxRemove" type="number" class="input" min="1" max="1000000" step="1" required aria-describedby="folder-max-remove-help" />
          <span id="folder-max-remove-help" class="help">{{ t('app.folderOptions.maxRemoveHelp') }}</span>
        </div>
        <div class="field">
          <label for="folder-confirm-files">{{ t('app.folderOptions.confirmFiles') }}</label>
          <input id="folder-confirm-files" v-model="form.confirmFiles" type="number" class="input" min="0" max="1000000" step="1" required aria-describedby="folder-confirm-files-help" />
          <span id="folder-confirm-files-help" class="help">{{ t('app.folderOptions.confirmFilesHelp') }}</span>
        </div>
        <div class="field">
          <label for="folder-confirm-size">{{ t('app.folderOptions.confirmSize') }}</label>
          <input id="folder-confirm-size" v-model="form.confirmMib" type="number" class="input" min="0" max="1073741824" step="any" required aria-describedby="folder-confirm-size-help" />
          <span id="folder-confirm-size-help" class="help">{{ t('app.folderOptions.confirmSizeHelp') }}</span>
        </div>
        <div class="field">
          <label for="folder-idle">{{ t('app.folderOptions.idle') }}</label>
          <input id="folder-idle" v-model="form.idle" type="number" class="input" min="0" max="525600" step="1" required aria-describedby="folder-idle-help" />
          <span id="folder-idle-help" class="help">{{ t('app.folderOptions.idleHelp') }}</span>
        </div>
      </div>
      <div>
        <label class="check"><input v-model="form.identical" type="checkbox" />{{ t('app.folderOptions.identical') }}</label>
        <p class="small muted">{{ t('app.folderOptions.identicalHelp') }}</p>
      </div>
      <RuleList id="folder-replace" v-model="form.replaceable" :legend="t('app.folderOptions.replaceable')" />
      <p class="small muted">{{ t('app.folderOptions.replaceNote') }}</p>
    </div>
  </details>

  <details class="more">
    <summary>{{ t('app.folderOptions.compat') }}</summary>
    <div class="stack">
      <p class="small muted">{{ t('app.folderOptions.compatNote') }}</p>
      <div class="form-grid">
        <div class="field">
          <label for="folder-read-limit">{{ t('app.folderOptions.readLimit') }}</label>
          <input id="folder-read-limit" v-model="form.readLimit" type="number" class="input" min="0.01" max="100000" step="any" aria-describedby="folder-read-limit-help" />
          <span id="folder-read-limit-help" class="help">{{ t('app.folderOptions.readLimitHelp') }}</span>
        </div>
        <div class="field">
          <label for="folder-network-errors">{{ t('app.folderOptions.networkErrors') }}</label>
          <input id="folder-network-errors" v-model="form.networkErrors" type="number" class="input" min="1" max="10000" step="1" required aria-describedby="folder-network-errors-help" />
          <span id="folder-network-errors-help" class="help">{{ t('app.folderOptions.networkErrorsHelp') }}</span>
        </div>
        <div class="field">
          <label for="folder-list-timeout">{{ t('app.folderOptions.listTimeout') }}</label>
          <input id="folder-list-timeout" v-model="form.listTimeout" type="number" class="input" min="0.1" max="3600" step="any" required aria-describedby="folder-list-timeout-help" />
          <span id="folder-list-timeout-help" class="help">{{ t('app.folderOptions.listTimeoutHelp') }}</span>
        </div>
        <div class="field">
          <label for="folder-clock-skew">{{ t('app.folderOptions.clockSkew') }}</label>
          <input id="folder-clock-skew" v-model="form.clockSkew" type="number" class="input" min="0" max="86400" step="any" required aria-describedby="folder-clock-skew-help" />
          <span id="folder-clock-skew-help" class="help">{{ t('app.folderOptions.clockSkewHelp') }}</span>
        </div>
      </div>
      <div class="field">
        <label for="folder-case">{{ t('app.folderOptions.case') }}</label>
        <select id="folder-case" v-model="form.caseSensitive" class="select">
          <option :value="null">{{ t('app.folderOptions.caseAuto') }}</option>
          <option :value="true">{{ t('app.folderOptions.caseOn') }}</option>
          <option :value="false">{{ t('app.folderOptions.caseOff') }}</option>
        </select>
      </div>
      <div>
        <label class="check"><input v-model="form.symlinks" type="checkbox" />{{ t('app.folderOptions.symlinks') }}</label>
        <p class="small muted">{{ t('app.folderOptions.symlinksHelp') }}</p>
      </div>
      <div>
        <label class="check"><input v-model="form.stableIds" type="checkbox" />{{ t('app.folderOptions.stableIds') }}</label>
        <p class="small muted">{{ t('app.folderOptions.stableIdsHelp') }}</p>
      </div>
    </div>
  </details>
</template>
