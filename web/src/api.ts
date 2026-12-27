export type Profile = {
  city: string; diet: string; budget: number; address: string; allergens: string[]
  lat?: number | null; lng?: number | null; memory?: boolean
}
export type Dish = { name: string; dish_id: string; price: number; eta_minutes: number; rating: number; veg_type: string; allergens: string[]; spice_level: number }
export type Item = Dish & { restaurant_id: string | null; quantity: number; subtotal: number; jain_friendly:boolean; shares?: {name:string; quantity:number; subtotal:number}[] }
export type Delivery = { restaurant_id:string; restaurant:string; eta_minutes:number; subtotal:number; is_open:boolean }
export type Recommendation = Dish & {restaurant: string; checks: string[]; labels:string[]}
export type Cart = { items: Item[]; deliveries: Delivery[]; total: number; budget: number; eta_minutes: number; restaurant_id: string | null; restaurant?: string; version: number; contributors?: string[]; shared:boolean; group_version:number; rules?: {veg:boolean; jain:boolean; allergens:string[]; max_eta:number|null; min_spice:number; max_spice:number} }
export type Memory = {count:number; dishes:[string,number][]; restaurants:[string,number][]; spice:number; spend:number; times:[string,number][]; suggestion:string; occasion:string}
export type Sort = 'match'|'cheap'|'fast'|'rating'|'mild'
export type Order = { order_id: string; status: string; cart: Cart; placed_at: number }
export type Reply = { type: 'done'; status: string; reply: string; cart: Cart; order: Order | null; mode: string; recommendations: Recommendation[]; has_more: boolean; confirmation_pending: boolean; alternative: boolean; limit: number }
export type Event = Reply | { type: 'tool'; name: string; args: object } | {type: 'tool_result'; name: string; ok: boolean; ms:number; result:object} | {type: 'text'; text: string} | {type: 'error'; reply: string}
export type Selection = {dish_id?: string; order_id?: string; more?: boolean; sort?:Sort}

export async function api<T>(path: string, token = '', body?: unknown, method = body ? 'POST' : 'GET'): Promise<T> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  if (token) headers.Authorization = 'Bearer ' + token
  const response = await fetch('/api/' + path, { method, headers, body: body ? JSON.stringify(body) : undefined })
  if (!response.ok) {
    const data = await response.json()
    throw new Error(typeof data.detail === 'string' ? data.detail : 'Check the information you entered.')
  }
  return response.json()
}

export async function streamUpdates<T>(token: string, path: string, signal: AbortSignal, update: (value:T) => void) {
  const response = await fetch('/api/' + path + '/events', {
    signal, headers: {Authorization: 'Bearer ' + token}
  })
  if (!response.ok || !response.body) throw new Error('Tracking unavailable')
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let pending = ''
  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    pending += value
    const chunks = pending.split('\n\n')
    pending = chunks.pop() || ''
    for (const chunk of chunks) {
      if (chunk.startsWith('data: ')) update(JSON.parse(chunk.slice(6)))
    }
  }
}

export async function chat(token: string, text: string, onEvent: (event: Event) => void, selection?: Selection) {
  const response = await fetch('/api/chat', {
    method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token },
    body: JSON.stringify({text, ...selection})
  })
  if (!response.ok || !response.body) throw new Error('Check your connection and sign in again if needed.')
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let pending = ''
  let finished = false
  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    pending += value
    const chunks = pending.split('\n\n')
    pending = chunks.pop() || ''
    for (const chunk of chunks) {
      if (!chunk.startsWith('data: ')) continue
      const event: Event = JSON.parse(chunk.slice(6))
      if (event.type === 'error') throw new Error(event.reply)
      onEvent(event)
      if (event.type === 'done') finished = true
    }
  }
  if (!finished) throw new Error('The connection dropped. Check your cart before trying again.')
}
