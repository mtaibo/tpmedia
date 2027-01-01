<script setup>
import { ref, watch } from 'vue'
import Icon from '@ui/Icon.vue'
import { t } from '@ui/i18n.js'
import MediaIcon from './MediaIcon.vue'

const props = defineProps({ item: { type: Object, required: true } })
const emit = defineEmits(['play', 'info'])

const loaded = ref(false)
const broken = ref(false)

watch(() => props.item.image, () => {
  loaded.value = false
  broken.value = false
})

function onCardClick() {
  // Movies play immediately on 1 click; series open their clean season/episode sheet.
  if (props.item.kind === 'series' && props.item.type === 'Series') {
    emit('info', props.item)
  } else {
    emit('play', props.item)
  }
}
</script>

<template>
  <div class="poster-card">
    <div class="art" role="button" tabindex="0" :aria-label="item.name" @click="onCardClick" @keydown.enter.prevent="onCardClick" @keydown.space.prevent="onCardClick">
      <img v-if="item.image && !broken" :src="item.image" :alt="item.name" loading="lazy" decoding="async" :class="{ ready: loaded }" @load="loaded = true" @error="broken = true" />
      <span v-else class="fallback"><Icon :name="item.kind === 'series' ? 'pages' : 'film'" :size="28" />{{ item.name }}</span>

      <span class="play" aria-hidden="true"><MediaIcon :name="item.kind === 'series' && item.type === 'Series' ? 'tv' : 'play'" :size="22" /></span>

      <button v-if="item.kind === 'movie'" type="button" class="more" :title="t('Details', 'Detalles')" :aria-label="t('Details', 'Detalles')" @click.stop="emit('info', item)" @keydown.enter.stop @keydown.space.stop><Icon name="ellipsis" :size="17" /></button>

      <span v-if="item.played" class="on-art mark" :title="t('Watched', 'Vista')"><Icon name="checkmark" :size="13" :weight="3" /></span>
      <span v-else-if="item.unplayed_count > 0 && item.kind === 'series'" class="on-art mark">{{ t(`${item.unplayed_count} left`, `Quedan ${item.unplayed_count}`) }}</span>
      <span v-if="item.progress > 0 && !item.played" class="seen-bar"><i :style="{ width: `${Math.min(100, item.progress)}%` }" /></span>
    </div>

    <div @click="onCardClick">
      <span class="poster-name">{{ item.name }}</span>
      <span class="poster-sub">{{ [item.year, item.runtime_min && `${item.runtime_min} min`].filter(Boolean).join(' · ') }}</span>
    </div>
  </div>
</template>

<style scoped>
.art img { opacity: 0; transition: opacity 0.28s; }
.art img.ready { opacity: 1; }
.fallback { display: flex; flex-direction: column; align-items: center; gap: 9px; padding: 14px; font-size: 14px; line-height: 1.3; font-weight: 600; text-align: center; color: var(--label-2); overflow-wrap: anywhere; }
.play { position: absolute; inset: 0; display: grid; place-items: center; color: #fff; background: rgba(0, 0, 0, 0.34); opacity: 0; transition: opacity 0.18s; }
@media (hover: hover) { .art:hover .play { opacity: 1; } }
.art:focus-visible .play { opacity: 1; }
.more { position: absolute; top: 8px; right: 8px; display: grid; place-items: center; width: 32px; height: 32px; border-radius: 50%; color: #fff; background: rgba(18, 18, 22, 0.74); }
.more:hover { background: rgba(18, 18, 22, 0.94); }
@media (hover: hover) { .more { opacity: 0; transition: opacity 0.16s; } .art:hover .more, .art:focus-within .more { opacity: 1; } }
.mark { top: 8px; left: 8px; }
.mark:has(svg) { padding: 5px; }
</style>
