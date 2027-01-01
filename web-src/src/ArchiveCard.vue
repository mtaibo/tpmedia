<script setup>
import { ref } from 'vue'
import Icon from '@ui/Icon.vue'
import { t } from '@ui/i18n.js'
import StarRating from './StarRating.vue'

defineProps({ item: { type: Object, required: true } })
const emit = defineEmits(['open'])
const broken = ref(false)
</script>

<template>
  <button type="button" class="arc-card" @click="emit('open', item)">
    <span class="art">
      <img v-if="!broken" :src="item.image" :alt="item.name" loading="lazy" decoding="async" @error="broken = true" />
      <Icon v-else name="film" :size="28" />
      <span v-if="item.installed" class="on-art disk">{{ t('On disk', 'En disco') }}</span>
      <span v-if="item.progress > 0" class="seen-bar"><i :style="{ width: `${Math.min(100, item.progress)}%` }" /></span>
    </span>
    <span class="poster-name">{{ item.name }}</span>
    <StarRating v-if="item.my_rating" readonly :value="item.my_rating" :size="16" />
    <span v-else class="poster-sub">{{ item.status === 'saved' ? t('Not watched', 'Sin ver') : item.status === 'watching' ? t('Halfway', 'A medias') : t('Not rated', 'Sin nota') }}</span>
  </button>
</template>

<style scoped>
.arc-card { display: block; align-self: start; width: 100%; }
.disk { top: 8px; left: 8px; }
</style>
