<script setup>
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrency, formatCurrencyWithDecimals } from '../utils/currency'

const { t, currentLocale, currentCurrency, translateProductName } = useI18n()

const STEP = 50
const DEBOUNCE_MS = 250

// Raw data
const result = ref(null) // last API response
const fullRestockCost = ref(0)
const budget = ref(0)
const loading = ref(true)
const error = ref(null)

const submitting = ref(false)
const submitError = ref(null)
const confirmation = ref(null)

const recommendations = computed(() => result.value?.recommendations ?? [])

// Round the slider max up to the step so the full restock cost is reachable
// (a range input snaps to multiples of step from min).
const sliderMax = computed(() => Math.ceil(fullRestockCost.value / STEP) * STEP)

const canSubmit = computed(
  () => recommendations.value.length > 0 && !submitting.value && !loading.value
)

const money = (value) => formatCurrency(value, currentCurrency.value)
const moneyExact = (value) => formatCurrencyWithDecimals(value, currentCurrency.value, 2)

const formatDate = (value) => {
  const date = new Date(value)
  if (isNaN(date.getTime())) return value || ''
  return date.toLocaleDateString(currentLocale.value === 'ja' ? 'ja-JP' : 'en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric'
  })
}

// Guards against out-of-order responses: only the latest request may update state
let requestSeq = 0

const loadRecommendations = async () => {
  const seq = ++requestSeq
  loading.value = true
  error.value = null
  try {
    const data = await api.getRestockingRecommendations(budget.value)
    if (seq !== requestSeq) return
    result.value = data
  } catch (err) {
    if (seq !== requestSeq) return
    error.value = t('restocking.loadFailed')
    console.error(err)
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}

// Debounce slider changes so dragging does not flood the API
let debounceTimer = null
watch(budget, () => {
  confirmation.value = null
  submitError.value = null
  // Mark as loading immediately so Place Order cannot use stale recommendations
  loading.value = true
  clearTimeout(debounceTimer)
  debounceTimer = setTimeout(loadRecommendations, DEBOUNCE_MS)
})

const init = async () => {
  loading.value = true
  error.value = null
  const seq = ++requestSeq
  try {
    // budget=0 is only used to learn the full restock cost (slider max)
    const data = await api.getRestockingRecommendations(0)
    if (seq !== requestSeq) return
    fullRestockCost.value = data.full_restock_cost
    result.value = data
    const initial = Math.round((sliderMax.value * 0.5) / STEP) * STEP
    if (initial > 0) {
      budget.value = initial // watcher loads recommendations for this budget
    } else {
      loading.value = false
    }
  } catch (err) {
    if (seq !== requestSeq) return
    error.value = t('restocking.loadFailed')
    loading.value = false
    console.error(err)
  }
}

const placeOrder = async () => {
  if (!canSubmit.value) return
  submitting.value = true
  submitError.value = null
  confirmation.value = null
  try {
    confirmation.value = await api.submitRestockingOrder({
      // Use the budget the shown recommendations were computed for
      budget: result.value.budget,
      items: recommendations.value.map(r => ({ sku: r.sku, quantity: r.recommended_quantity }))
    })
  } catch (err) {
    submitError.value = err.response?.data?.detail || t('restocking.submitFailed')
    console.error(err)
  } finally {
    submitting.value = false
  }
}

onMounted(init)
onBeforeUnmount(() => clearTimeout(debounceTimer))
</script>

<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div v-if="error && !result" class="error">{{ error }}</div>
    <div v-else-if="!result" class="loading">{{ t('common.loading') }}</div>
    <div v-else>
      <div class="card">
        <div class="budget-header">
          <label for="budget-slider" class="budget-label">{{ t('restocking.budgetSlider') }}</label>
          <span class="budget-value">{{ money(budget) }}</span>
        </div>
        <input
          id="budget-slider"
          v-model.number="budget"
          class="budget-slider"
          type="range"
          min="0"
          :max="sliderMax"
          :step="STEP"
          :disabled="sliderMax === 0"
        />
        <div class="budget-scale">
          <span>{{ money(0) }}</span>
          <span>{{ t('restocking.fullRestockCost') }}: {{ money(fullRestockCost) }}</span>
        </div>
      </div>

      <div v-if="error" class="error">{{ error }}</div>

      <div class="stats-grid">
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.budget') }}</div>
          <div class="stat-value">{{ money(result.budget) }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.totalCost') }}</div>
          <div class="stat-value">{{ money(result.total_cost) }}</div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t('restocking.remainingBudget') }}</div>
          <div class="stat-value">{{ money(result.remaining_budget) }}</div>
        </div>
        <div class="stat-card warning">
          <div class="stat-label">{{ t('restocking.leadTime') }}</div>
          <div class="stat-value">{{ t('restocking.days', { count: result.lead_time_days }) }}</div>
        </div>
      </div>

      <div class="card" :class="{ stale: loading }">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.recommendedItems') }} ({{ recommendations.length }})</h3>
          <button
            type="button"
            class="place-order-btn"
            :disabled="!canSubmit"
            @click="placeOrder"
          >
            {{ submitting ? t('restocking.submitting') : t('restocking.placeOrder') }}
          </button>
        </div>

        <div v-if="submitError" class="error">{{ submitError }}</div>

        <div v-if="confirmation" class="confirmation" role="status">
          <strong>{{ t('restocking.orderPlaced') }}</strong>
          <span>{{ t('restocking.orderId') }}: {{ confirmation.id }}</span>
          <span>{{ t('restocking.totalCost') }}: {{ money(confirmation.total_cost) }}</span>
          <span>
            {{ t('restocking.leadTime') }}: {{ t('restocking.days', { count: confirmation.lead_time_days }) }}
            ({{ t('restocking.expectedDelivery') }}: {{ formatDate(confirmation.expected_delivery) }})
          </span>
          <router-link to="/orders">{{ t('restocking.viewOrders') }}</router-link>
        </div>

        <div v-if="loading" class="loading">{{ t('common.loading') }}</div>
        <div v-else-if="recommendations.length === 0" class="empty">{{ t('restocking.empty') }}</div>
        <div v-else class="table-container">
          <table>
            <thead>
              <tr>
                <th>{{ t('restocking.table.sku') }}</th>
                <th>{{ t('restocking.table.name') }}</th>
                <th>{{ t('restocking.table.trend') }}</th>
                <th class="num">{{ t('restocking.table.currentStock') }}</th>
                <th class="num">{{ t('restocking.table.forecastedDemand') }}</th>
                <th class="num">{{ t('restocking.table.shortfall') }}</th>
                <th class="num">{{ t('restocking.table.quantity') }}</th>
                <th class="num">{{ t('restocking.table.unitCost') }}</th>
                <th class="num">{{ t('restocking.table.lineTotal') }}</th>
                <th class="num">{{ t('restocking.table.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in recommendations" :key="item.sku">
                <td><strong>{{ item.sku }}</strong></td>
                <td>{{ translateProductName(item.name) }}</td>
                <td>
                  <span :class="['badge', item.trend]">{{ t(`trends.${item.trend}`) }}</span>
                </td>
                <td class="num">{{ item.current_stock.toLocaleString() }}</td>
                <td class="num">{{ item.forecasted_demand.toLocaleString() }}</td>
                <td class="num">{{ item.shortfall.toLocaleString() }}</td>
                <td class="num">
                  <strong>{{ item.recommended_quantity.toLocaleString() }}</strong>
                  <span
                    v-if="!item.fully_covered"
                    class="badge warning partial"
                    :title="t('restocking.partialHint')"
                  >{{ t('restocking.partial') }}</span>
                </td>
                <td class="num">{{ moneyExact(item.unit_cost) }}</td>
                <td class="num"><strong>{{ moneyExact(item.line_total) }}</strong></td>
                <td class="num">{{ t('restocking.days', { count: item.lead_time_days }) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.budget-header {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 0.75rem;
}

.budget-label {
  font-size: 0.875rem;
  font-weight: 600;
  color: #475569;
  text-transform: uppercase;
  letter-spacing: 0.05em;
}

.budget-value {
  font-size: 1.5rem;
  font-weight: 700;
  color: #0f172a;
  letter-spacing: -0.025em;
}

.budget-slider {
  width: 100%;
  accent-color: #2563eb;
}

.budget-scale {
  display: flex;
  justify-content: space-between;
  margin-top: 0.375rem;
  font-size: 0.813rem;
  color: #64748b;
}

.stale {
  opacity: 0.85;
}

.place-order-btn {
  padding: 0.5rem 1.25rem;
  background: #2563eb;
  color: white;
  border: none;
  border-radius: 6px;
  font-size: 0.875rem;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.2s ease;
}

.place-order-btn:hover:not(:disabled) {
  background: #1d4ed8;
}

.place-order-btn:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}

.confirmation {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.375rem 1.25rem;
  background: #f0fdf4;
  border: 1px solid #bbf7d0;
  color: #166534;
  padding: 1rem;
  border-radius: 8px;
  margin-bottom: 1rem;
  font-size: 0.938rem;
}

.confirmation a {
  color: #2563eb;
  font-weight: 600;
}

.empty {
  text-align: center;
  padding: 2rem;
  color: #64748b;
  font-size: 0.938rem;
}

.num {
  text-align: right;
  white-space: nowrap;
}

.partial {
  margin-left: 0.5rem;
}
</style>
