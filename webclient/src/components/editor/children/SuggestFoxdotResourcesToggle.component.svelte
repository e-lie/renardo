<script lang="ts">
  import { onMount } from 'svelte';
  import { apiClient } from '../../../api-client/rest/api';
  import { logger } from '../../../services/logger.service';
  import { useI18nStore } from '../../../store/i18n/I18n.store';

  const { getters: i18nGetters } = useI18nStore();
  const { translate } = i18nGetters;

  let suggestFoxdotResources = $state(true);
  let loaded = $state(false);
  let saving = $state(false);

  onMount(async () => {
    try {
      const response = await apiClient.get('/api/init/status');
      suggestFoxdotResources = response.suggest_foxdot_resources ?? true;
    } catch (error) {
      logger.error('SuggestFoxdotResourcesToggle', 'Failed to load suggestion setting', error);
    } finally {
      loaded = true;
    }
  });

  async function toggleSuggestion() {
    const enabled = !suggestFoxdotResources;
    saving = true;
    try {
      const response = await apiClient.post('/api/init/suggestion', { enabled });
      suggestFoxdotResources = response.suggest_foxdot_resources ?? enabled;
    } catch (error) {
      logger.error('SuggestFoxdotResourcesToggle', 'Failed to save suggestion setting', error);
    } finally {
      saving = false;
    }
  }
</script>

<div class="space-y-2">
  <label class="flex items-center justify-between">
    <span class="text-sm font-medium text-surface-900 dark:text-surface-50">
      {$translate('suggestFoxdotResources')}
    </span>
    <input
      type="checkbox"
      class="toggle"
      checked={suggestFoxdotResources}
      disabled={!loaded || saving}
      onchange={toggleSuggestion}
    />
  </label>
  <p class="text-xs text-surface-600 dark:text-surface-400">
    {$translate('suggestFoxdotResourcesDescription')}
  </p>
</div>
