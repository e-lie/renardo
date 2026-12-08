<script lang="ts">
  import { useI18nStore } from '../../../store/i18n/I18n.store';
  import { useInitializationStore } from '../../../store/initialization/Initialization.store';

  const { getters: i18nGetters } = useI18nStore();
  const { translate } = i18nGetters;

  const { actions, getters } = useInitializationStore();
  const { suggestFoxdotResources } = getters;

  let saving = $state(false);

  async function toggleSuggestion() {
    saving = true;
    try {
      await actions.setSuggestionEnabled(!$suggestFoxdotResources);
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
      checked={$suggestFoxdotResources}
      disabled={saving}
      onchange={toggleSuggestion}
    />
  </label>
  <p class="text-xs text-surface-600 dark:text-surface-400">
    {$translate('suggestFoxdotResourcesDescription')}
  </p>
</div>
