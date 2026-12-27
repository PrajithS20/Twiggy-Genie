import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { ArrowUp, ArrowRight, Bell, ChevronDown, Clock, Leaf, History, MapPin, Mic, Minus, Plus, ShoppingBag, Store, Volume2, Users, Settings2, Check, ShieldCheck, Coins, LayoutGrid, LogOut } from 'lucide-react'
import '@fontsource/dm-serif-display/latin-400.css'
import { Modal, Trace, Recommendations, FoodPhoto, Breakdown, type ToolCall } from './ui'
import { MotionConfig } from 'motion/react'
import '@fontsource-variable/dm-sans/wght.css'
import { api, chat, streamUpdates, type Reply, type Selection, type Cart, type Order, type Profile, type Memory } from './api'
import { Evaluation } from './Evaluation'
import { GroupOrder, ShareOrder } from './GroupOrder'
import { ProfileForm } from './ProfileForm'
import './style.css'

type Turn = { question: string; answer: string; tools: ToolCall[]; status: string; result?: Reply }
type Recognition = { lang: string; start: () => void; stop: () => void; onend: () => void; onerror: () => void; onresult: (event: {results: {transcript:string}[][]}) => void }
const SpeechInput = (window as Window & {SpeechRecognition?: new () => Recognition; webkitSpeechRecognition?: new () => Recognition})
const Recognizer = SpeechInput.SpeechRecognition || SpeechInput.webkitSpeechRecognition
const stages = ['PLACED','ACCEPTED','PREPARING','OUT_FOR_DELIVERY','DELIVERED']
const labels = ['Placed','Accepted','Preparing','On the way','Delivered']
const group = new URLSearchParams(window.location.hash.slice(1)).get('group')

function mealSuggestion() {
  const hour = Number(new Intl.DateTimeFormat('en-GB',{hour:'2-digit',hourCycle:'h23',timeZone:'Asia/Kolkata'}).format(new Date()))
  if (hour < 11) return 'Dosa for breakfast'
  if (hour < 16) return 'A light lunch in 30 minutes'
  if (hour < 19) return 'Evening street food'
  return 'A vegetarian dinner under ₹350'
}

function GenieApp() {
  const [token, setToken] = useState(sessionStorage.getItem('twiggy-token') || '')
  const [profile, setProfile] = useState<Profile>()
  const [memory, setMemory] = useState<Memory>()
  const [cart, setCart] = useState<Cart>()
  const [order, setOrder] = useState<Order>()
  const [turns, setTurns] = useState<Turn[]>([])
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [panel, setPanel] = useState('')
  const [orders, setOrders] = useState<Order[]>([])
  const [weather, setWeather] = useState('')
  const [mobileCart, setMobileCart] = useState(false)
  const [listening, setListening] = useState(false)
  const [voice, setVoice] = useState(false)
  const recognition = useRef<Recognition | null>(null)
  const history = useRef<HTMLDivElement>(null)
  const input = useRef<HTMLInputElement>(null)


  function signOut() {
    sessionStorage.removeItem('twiggy-token')
    window.speechSynthesis?.cancel()
    recognition.current?.stop()
    setToken('')
    setTurns([])
    setOrders([])
    setOrder(undefined)
    setCart(undefined)
    setProfile(undefined)
    setMemory(undefined)
    setPanel('')
  }

  async function load(key: string) {
    const [p,c] = await Promise.all([api<Profile>('profile',key),api<Cart>('cart',key)])
    if (profile) setTurns([])
    setProfile(p)
    setCart(c)
    sessionStorage.setItem('twiggy-token',key)
    setToken(key)
    setPanel('')
    setError('')
  }

  useEffect(() => {
    if (token) load(token).catch(() => {signOut(); setError('Please sign in again.')})
  }, [token])

  useEffect(() => {
    if (!profile) return
    const controller = new AbortController()
    setWeather('')
    fetch('/api/weather/'+profile.city,{signal:controller.signal}).then(r=>r.json())
      .then(data=>setWeather(data.suggestion || '')).catch(()=>{})
    return () => controller.abort()
  }, [profile?.city])

  useEffect(() => {
    if (!token || !profile || group) return
    let active = true
    api<Memory>('memory',token).then(value=>{if(active) setMemory(value)}).catch(()=>{if(active) setMemory(undefined)})
    return ()=>{active=false}
  },[token,profile,order?.order_id,order?.status])

  useEffect(() => {
    if (!token || panel !== 'Orders') return
    api<Order[]>('orders',token).then(setOrders).catch(e=>setError(e.message))
  }, [panel,token])

  useEffect(() => {
    const pane = history.current
    if (!pane) return
    const latest = pane.lastElementChild
    if (!latest) return
    const top = latest.getBoundingClientRect().top - pane.getBoundingClientRect().top
    pane.scrollTop = Math.min(pane.scrollHeight - pane.clientHeight, pane.scrollTop + top)
  }, [turns])

  useEffect(() => {
    if (!order || ['CANCELLED','DELIVERED'].includes(order.status)) return
    const controller = new AbortController()
    streamUpdates<Order>(token,'orders/'+order.order_id,controller.signal,setOrder).catch(() => {
      if (!controller.signal.aborted) setError('Unable to refresh delivery status. Ask Genie to track your order.')
    })
    return () => controller.abort()
  }, [order?.order_id,token])

  useEffect(() => {
    if (!token || group || busy) return
    let active = true
    const controller = new AbortController()
    const refresh = () => {
      api<Cart>('cart',token).then(current => { if (active) setCart(old=>old && old.version > current.version ? old : current) })
        .catch(() => { if (active) setError('Could not refresh cart.') })
    }
    async function watch() {
      while (active) {
        try {
          await streamUpdates<Cart>(token,'cart',controller.signal,current=>{
            if (active) setCart(old=>old && old.version > current.version ? old : current)
          })
        } catch {
          if (active) refresh()
          break
        }
      }
    }
    if (cart?.shared) void watch()
    const timer = window.setInterval(refresh,cart?.shared ? 15000 : 5000)
    return () => { active = false; controller.abort(); window.clearInterval(timer) }
  }, [token,busy,cart?.shared])

  function speak(text: string) {
    if (!window.speechSynthesis) return
    window.speechSynthesis.cancel()
    const speech = new SpeechSynthesisUtterance(text)
    speech.lang = 'en-IN'
    window.speechSynthesis.speak(speech)
  }

  function listen() {
    if (listening) return recognition.current?.stop()
    if (!Recognizer) return setError('This browser has no speech input. Try typing your order.')
    const mic = new Recognizer()
    recognition.current = mic
    mic.lang = 'en-IN'
    mic.onend = () => setListening(false)
    mic.onerror = () => setError('Voice input failed. Check microphone permissions or type your order.')
    mic.onresult = e => { setDraft(e.results[0][0].transcript); setVoice(true); input.current?.focus() }
    mic.start()
    setListening(true)
    setError('')
  }

  function changeLast(patch: (turn: Turn) => Turn) {
    setTurns(old => [...old.slice(0,-1),patch(old[old.length-1])])
  }

  async function send(text: string, selection?: Selection) {
    const question = text.trim()
    if (!question || busy || !token) return
    setPanel('')
    setMobileCart(false)
    setDraft('')
    setError('')
    setBusy(true)
    setTurns(old => [...old,{question,answer:'',tools:[],status:''}])
    try {
      await chat(token,question,event => {
        if (event.type === 'tool') changeLast(t => ({...t,tools:[...t.tools,{name:event.name,args:event.args}]}))
        if (event.type === 'tool_result') changeLast(t => ({...t,tools:t.tools.map((tool,i) => i === t.tools.length-1 ? {...tool,ok:event.ok,ms:event.ms,result:event.result} : tool)}))
        if (event.type === 'text') changeLast(t => ({...t,answer:t.answer + event.text}))
        if (event.type === 'done') {
          setCart(event.cart)
          if (event.order) setOrder(event.order)
          changeLast(t => ({...t,status:event.status,answer:event.reply,result:event}))
          if (voice) speak(event.reply)
        }
      },selection)
    } catch (error) {
      setError((error as Error).message)
      setCart(await api<Cart>('cart',token).catch(() => cart))
    } finally {
      setBusy(false)
      input.current?.focus()
    }
  }

  async function editItem(id: string, quantity: number) {
    setBusy(true)
    setError('')
    try {
      const changed = await api<Cart>('cart',token,{dish_id:id,quantity},'PUT')
      setCart(changed)
    } catch (error) { setError((error as Error).message) }
    finally { setBusy(false) }
  }

  const last = turns.at(-1)
  const preview = turns.filter(turn=>turn.status !== 'info' && turn.status !== 'options').at(-1)
  const awaiting = preview?.status === 'preview' || preview?.status === 'reconfirm'
  const changed = awaiting && preview?.result?.cart.version !== cart?.version
  const groupChanged = changed && (cart?.group_version ?? 0) > (preview?.result?.cart.version ?? 0)
  const prompts = ['Spicy food under ₹300', weather || mealSuggestion(), 'Something sweet under ₹150']
  const profileButton = () => setPanel('Preferences')
  const diet = profile?.diet === 'jain' || cart?.rules?.jain ? 'Jain' : profile?.diet === 'veg' || cart?.rules?.veg ? 'Vegetarian' : profile?.diet === 'nonveg' ? 'Non-vegetarian' : 'Eggetarian'
  const allergies = [...new Set([...(profile?.allergens ?? []), ...(cart?.rules?.allergens ?? [])])].map(a => a === 'peanut' ? 'peanuts' : a.replace('_',' ')).join(', ')
  const approval = changed || !awaiting ? 'Review order' : preview?.status === 'reconfirm' ? 'Confirm again' : 'Confirm order'
  return <main>
    <header>
      <div className="brand"><img src="/genie.png" alt=""/>Twiggy Genie</div>
      {profile && <div className="account">
        <button className="place" disabled={busy} onClick={profileButton}><MapPin size={18}/><span>{[profile.address,profile.city].filter(Boolean).join(', ')}</span><ChevronDown size={16}/></button>
        <button disabled={busy} onClick={()=>setPanel('Orders')}><History size={23}/>Orders</button>
        {!group && <button className="pill" onClick={()=>setPanel('Group order')}><Users size={22}/>Group order</button>}
        <button className="avatar" aria-label="Account" onClick={()=>setPanel('Account')}>{profile.city[0]}</button>
      </div>}
    </header>
    {error && <p className="error" role="alert">{error}</p>}
    {!profile || !cart ? <div className="welcome">
      <div className="welcome-art"><h1>What are you craving?</h1><p>Tell Genie your tastes, budget and timing.</p></div>
      <ProfileForm token="" onSave={load}/>
    </div> : <>
      {group ? <GroupOrder code={group} token={token}/> : <div className="workspace">
        <section className="chat">
          <h1>What are you craving?<span aria-hidden="true" className="rays">✦</span></h1>
          <div className="preferences">
            <button className="pill" onClick={profileButton}><Leaf/>{diet}</button>
            {allergies && <button className="pill" onClick={profileButton}><ShieldCheck/>No {allergies}</button>}
            <button className="pill" onClick={profileButton}><span className="orange">₹</span>{cart.budget} budget</button>
            <button className="pill" aria-label="Edit preferences" onClick={profileButton}><Settings2/></button>
          </div>
          <div className="history" ref={history} role="log">
            {!turns.length && <div className="intro">
              <img src="/genie.png" alt=""/>
              <h3>Try asking Genie</h3>
              <div className="suggestions">{prompts.map(prompt => <button className="pill" key={prompt} onClick={() => send(prompt)} disabled={busy}>{prompt}</button>)}</div>
              {memory?.count ? <div className="suggestions">
                <button className="pill" onClick={() => send('My usual')} disabled={busy}>My usual</button>
                <button className="pill" onClick={() => send(memory.suggestion)} disabled={busy}>{memory.occasion} favourite · {memory.suggestion}</button>
              </div> : null}
            </div>}
            {turns.map((turn,i) => <div key={i} className="turn">
              <p className="question">{turn.question}</p>
              <div className="genie"><img src="/genie.png" alt=""/><b>Genie</b>
                <button aria-label="Read replies aloud" aria-pressed={voice} onClick={() => {setVoice(!voice); if(voice) window.speechSynthesis?.cancel(); else speak(turn.answer)}}><Volume2 size={21}/></button>
              </div>
              <div className="response"><Trace tools={turn.tools} status={turn.status}/>
                <div className="reply">{turn.answer || (busy && i === turns.length-1 ? 'Checking…' : '')}</div>
              </div>
              {turn.result?.recommendations.length ? <Recommendations items={turn.result.recommendations} cart={i === turns.length-1 ? cart : turn.result.cart} historical={i !== turns.length-1} disabled={busy || i !== turns.length-1 || turn.result.cart.version !== cart.version} choose={dish=>send('Select '+dish.name,{dish_id:dish.dish_id})}/> : null}
              {i === turns.length-1 && !busy && <div className="suggestions">
                {!!turn.result?.recommendations.length && turn.result.cart.version === cart.version &&
                  <select className="sort-options" aria-label="Compare by" value="" onChange={event=>{
                    const sort = event.target.value as Selection['sort']
                    send('Compare by ' + event.target.selectedOptions[0].text, {sort})
                  }}>
                    <option value="" disabled>Compare by</option>
                    <option value="match">Best match</option><option value="cheap">Cheapest</option>
                    <option value="fast">Fastest</option><option value="rating">Highest rated</option>
                    <option value="mild">Less spicy</option>
                  </select>}
                {turn.result?.alternative && !turn.result.recommendations.length && <button className="pill" onClick={()=>send('Show alternatives')}>Show alternatives</button>}
                {turn.result?.recommendations.length && cart.items.length ? <button className="pill" onClick={()=>send('Make it milder')}><Settings2 size={18}/>Make it milder</button> : null}
                {turn.result?.has_more && <button className="pill" onClick={()=>send('Show more options',{more:true})}><LayoutGrid size={18}/>Show more options</button>}
                {awaiting && !changed && <button className="pill" onClick={()=>send('no')}>Not now</button>}
              </div>}
            </div>)}
          </div>
          <form className="composer" onSubmit={e => {e.preventDefault(); send(draft)}}>
            <input ref={input} aria-label="Message Genie" placeholder={listening ? 'Listening…' : 'Ask Genie or change your order…'} maxLength={1000} value={draft} onChange={e => setDraft(e.target.value)}/>
            {listening && <span className="wave" aria-label="Listening">{[0,1,2,3,4].map(i=><i key={i} style={{animationDelay:i*.1+'s'}}/>)}</span>}
            <button type="button" aria-label="Speak your order" aria-pressed={listening} disabled={busy} onClick={listen}><Mic size={25}/></button>
            <button type="submit" aria-label="Send message" disabled={!draft.trim() || busy}><ArrowUp size={26}/></button>
          </form>
        </section>
        <aside className={mobileCart ? 'expanded' : ''}>
          <button className="mobile-cart" aria-expanded={mobileCart} onClick={()=>setMobileCart(!mobileCart)}><ShoppingBag/>Your cart · ₹{cart.total}<ChevronDown/></button>
          <section className="cart">
            <h2><ShoppingBag size={21}/>Your cart <span>{cart.items.reduce((sum,item)=>sum+item.quantity,0)}</span></h2>
            {cart.restaurant && <div className="store"><Store/>{cart.restaurant}</div>}
            {!cart.items.length ? <p className="empty">Your cart is empty.</p> : <>
              {cart.items.map(item => <div className="item" key={item.dish_id}>
                <FoodPhoto name={item.name}/><strong>{item.name}</strong>
                <div className="counter">
                  <button disabled={busy} aria-label={'Remove one ' + item.name} onClick={() => editItem(item.dish_id,item.quantity-1)}><Minus size={18}/></button>
                  {item.quantity}
                  <button disabled={busy} aria-label={'Add one ' + item.name} onClick={() => editItem(item.dish_id,item.quantity+1)}><Plus size={18}/></button>
                </div><strong>₹{item.subtotal}</strong>
              </div>)}
              {cart.shared && <Breakdown items={cart.items}/>}
              <div className="checks"><h3>Order checks</h3>
              <div className="fact"><Store/>Restaurant open<Check/></div>
              <div className="fact"><Clock/>Delivery <b>{cart.eta_minutes} min{cart.rules?.max_eta ? ` / ${cart.rules.max_eta} min` : ''}</b></div>
              <div className="fact"><Leaf/>{diet}<Check/></div>
              {allergies && <div className="fact"><ShieldCheck/>No {allergies} listed<Check/></div>}
              <div className="fact">Spice <b>{[...new Set(cart.items.map(d=>d.spice_level))].join(', ')}/5</b>
                {cart.rules && (cart.rules.min_spice > 0 || cart.rules.max_spice < 5) && <span>{cart.rules.min_spice}–{cart.rules.max_spice} requested</span>}</div>
              </div>
            </>}
            <div className="fact"><Coins/>Budget <b>₹{cart.total} / ₹{cart.budget}</b></div>
            <progress value={cart.total} max={cart.budget} aria-label="Budget used"/>
            {!!cart.items.length && <>
              <div className="total">Total <b>₹{cart.total}</b></div>
              {groupChanged && <p role="status" className="notice">A guest changed the cart. Review the updated order before confirming.</p>}
              <button className="primary" disabled={busy} onClick={()=>send(approval === 'Review order' ? 'preview order' : 'yes')}>{approval}<ArrowRight/></button>
              {awaiting && !changed && <p className="hint">Or reply “yes” in chat</p>}
            </>}
          </section>
          {order && <section className="tracking">
            <h2><Bell size={19}/>{order.status === 'CANCELLED' ? 'Order cancelled' : labels[stages.indexOf(order.status)]}</h2>
            <p>{order.cart.items.map(i => i.name).join(', ')} · ₹{order.cart.total}</p>
            {order.status !== 'CANCELLED' && <div className="progress">{stages.map((s,i) => <span key={s} className={i <= stages.indexOf(order.status) ? 'active' : ''}/>)}</div>}
            {stages.indexOf(order.status) >= 0 && stages.indexOf(order.status) < 3 && <button disabled={busy} onClick={() => send('cancel order')}>Cancel order</button>}
          </section>}
        </aside>
      </div>}
      {panel && <Modal title={panel} close={()=>setPanel('')}>
        {panel === 'Preferences' && <ProfileForm profile={profile} token={token} onSave={load}/>}
        {panel === 'Account' && <div className="account-menu">
          <button onClick={profileButton}>Food preferences</button>
          <button onClick={()=>setPanel('Order memory')}>Order memory</button>
          <button onClick={()=>setPanel('Evaluation')}>Evaluation results</button>
          <button disabled={busy} onClick={signOut}><LogOut size={18}/>Sign out</button>
        </div>}
        {panel === 'Order memory' && <div className="orders">
          {memory?.count ? <>
            <p>Based on {memory.count} recent orders</p>
            <p>Frequent dishes · {memory.dishes.map(([name,count])=>name+' × '+count).join(', ')}</p>
            <p>Favourite restaurants · {memory.restaurants.map(([name,count])=>name+' × '+count).join(', ')}</p>
            <p>Typical spend ₹{memory.spend} · Spice {memory.spice}/5</p>
            <p>Order times · {memory.times.map(([name,count])=>name+' × '+count).join(', ')}</p>
            <button disabled={busy || !!cart.items.length} onClick={()=>send('My usual')}>Review my usual</button>
          </> : <p>{profile.memory === false ? 'Order memory is off.' : 'Your preferences will appear after your first order.'}</p>}
          <button onClick={profileButton}>Manage preferences</button>
        </div>}
        {panel === 'Evaluation' && <Evaluation token={token}/>}
        {panel === 'Group order' && (cart.items.length ? <ShareOrder token={token} onInvite={()=>setCart({...cart,shared:true})}/> : <p>Add a dish to invite friends to your restaurant.</p>)}
        {panel === 'Orders' && <div className="orders">{orders.length ? orders.map(row=><article key={row.order_id}>
          <b>{row.cart.restaurant || row.cart.restaurant_id} · ₹{row.cart.total}</b>
          <p>{row.cart.items.map(item=>item.name).join(', ')}</p>
          <small>{new Date(row.placed_at*1000).toLocaleString('en-IN')} · {row.status.replaceAll('_',' ')}</small>
          <button disabled={busy || !!cart.items.length} onClick={()=>send('Repeat this order',{order_id:row.order_id})}>Reorder</button>
        </article>) : <p>No orders yet.</p>}</div>}
      </Modal>}
    </>}
  </main>
}

createRoot(document.getElementById('root')!).render(<MotionConfig reducedMotion="user"><GenieApp/></MotionConfig>)

