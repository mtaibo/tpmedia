<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import Icon from '@ui/Icon.vue'
import { t } from '@ui/i18n.js'
import { bytes, get } from './media.js'

const emit = defineEmits(['count'])
const list = ref(null)
let timer = null

async function load() {
  try {
    const res = await get('/downloads')
    list.value = res.downloads || []
    emit('count', list.value.length)
  } catch {
    list.value = list.value || []
  }
}
onMounted(() => { load(); timer = setInterval(load, 5000) })
onBeforeUnmount(() => clearInterval(timer))

// Sonarr and Radarr say «hh:mm:ss», with the days in front when there are any («1.04:20:00»).
function left(eta) {
  const m = /^(?:(\d+)\.)?(\d+):(\d+):\d+$/.exec(eta)
  if (!m) return eta
  const [days, hours, mins] = m.slice(1).map(n => Number(n || 0))
  if (days) return t(`${days} d ${hours} h left`, `quedan ${days} d y ${hours} h`)
  if (hours) return t(`${hours} h ${mins} min left`, `quedan ${hours} h y ${mins} min`)
  return mins ? t(`${mins} min left`, `quedan ${mins} min`) : t('almost there', 'ya casi está')
}

const state = d => ({
  downloading: t('Downloading', 'Descargando'),
  importPending: t('Moving to the library', 'Pasándola a la biblioteca'),
  importing: t('Moving to the library', 'Pasándola a la biblioteca'),
  importBlocked: t('Import needs attention', 'Importación pendiente de revisar'),
  failedPending: t('Failed', 'Ha fallado'),
  queued: t('Waiting', 'En espera'),
  paused: t('Paused', 'En pausa'),
}[d.state] || d.state)
</script>

<template>
  <header class="view-head"><h1>{{ t('Downloads', 'Descargas') }}</h1></header>

  <div v-if="list && !list.length" class="empty">
    <Icon name="download" :size="42" class="empty-icon" />
    <h3>{{ t('Nothing downloading', 'No se está descargando nada') }}</h3>
    <p>{{ t('What you ask for shows here while it arrives.', 'Lo que pidas aparece aquí mientras llega.') }}</p>
  </div>

  <div v-else-if="list" class="list">
    <article v-for="(d, i) in list" :key="i">
      <div class="what">
        <h2>{{ d.title }}</h2>
        <p class="secondary"><template v-if="d.kind === 'series' && d.detail">{{ d.detail }} · </template>{{ state(d) }}</p>
        <p v-if="d.problem" class="problem">{{ d.problem }}</p>
      </div>
      <strong>{{ Math.round(d.progress) }}<small> %</small></strong>
      <i class="track"><i :style="{ width: `${d.progress}%` }" /></i>
      <p class="secondary foot">{{ bytes(d.size) }}<template v-if="d.eta"> · {{ left(d.eta) }}</template></p>
    </article>
  </div>
</template>

<style scoped>
.list { display: grid; gap: 12px; max-width: 900px; }
article { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 14px 20px; align-items: start; padding: 20px 24px; border-radius: 22px; background: var(--fill-4); }
h2 { font-size: 20px; line-height: 1.2; font-weight: 600; letter-spacing: -0.018em; overflow-wrap: anywhere; }
.what p { margin-top: 3px; font-size: 15px; }
strong { font-size: 34px; line-height: 1; font-weight: 600; letter-spacing: -0.035em; }
strong small { font-size: 18px; letter-spacing: 0; color: var(--label-3); }
.track { grid-column: 1 / -1; height: 8px; border-radius: 4px; background: var(--fill-3); overflow: hidden; }
.track i { display: block; height: 100%; border-radius: 4px; background: var(--accent); transition: width 0.4s; }
.foot { grid-column: 1 / -1; margin-top: -6px; font-size: 15px; }
.what .problem { color: var(--orange); }
</style>
