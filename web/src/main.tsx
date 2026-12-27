import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { ArrowUp, ArrowRight, Bell, ChevronDown, Clock, Leaf, History, MapPin, Mic, Minus, Phone, PhoneOff, Plus, ShoppingBag, Store, Volume2, Users, Settings2, Check, ShieldCheck, Coins, LayoutGrid, LogOut } from 'lucide-react'
import '@fontsource/dm-serif-display/latin-400.css'
import { Modal, Trace, Recommendations, FoodPhoto, Breakdown, type ToolCall } from './ui'
import { MotionConfig } from 'motion/react'
import '@fontsource-variable/dm-sans/wght.css'
import { api, chat, streamUpdates, type Reply, type Selection, type Cart, type Delivery, type Order, type Profile, type Memory } from './api'
import { Evaluation } from './Evaluation'
import { GroupOrder, ShareOrder } from './GroupOrder'
import { ProfileForm } from './ProfileForm'
import { dictate, greetings, spokenReply, type Language } from './voice'
import './style.css'

type Turn = { question: string; answer: string; tools: ToolCall[]; status: string; result?: Reply }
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

function DeliveryRows({deliveries}:{deliveries:Delivery[]}) {
  return <>{deliveries.map(d=><div className="fact" key={d.restaurant_id}>
    <Store/>{d.restaurant}<b>{d.is_open ? `${d.eta_minutes} min` : 'Closed'}</b>
  </div>)}</>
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
  const [calling, setCalling] = useState(false)
  const [language, setLanguage] = useState<Language>(() => {
    const saved = localStorage.getItem('twiggy-call-language')
    return saved === 'hi' || saved === 'hinglish' ? saved : 'en'
  })
  const [callSide, setCallSide] = useState<'left'|'right'>('right')
  const [callMinimized, setCallMinimized] = useState(false)
  const [callReply, setCallReply] = useState('')
  const [callResult, setCallResult] = useState<Reply>()
  const [speaking, setSpeaking] = useState(false)
  const [preparingAudio, setPreparingAudio] = useState(false)
  const [voiceError, setVoiceError] = useState('')
  const retryVoice = useRef<()=>void>(undefined)
  const callActive = useRef(false)
  const recognition = useRef<ReturnType<typeof dictate>>(undefined)
  const stopPlayback = useRef<()=>void>(undefined)
  const history = useRef<HTMLDivElement>(null)
  const input = useRef<HTMLInputElement>(null)


  function signOut() {
    sessionStorage.removeItem('twiggy-token')
    endCall()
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

  async function speak(text: string, mode: Language = calling ? language : 'en') {
    stopPlayback.current?.()
    setVoiceError('')
    const request = new AbortController()
    let audio: HTMLAudioElement | undefined
    let url: string | undefined
    const finish = () => {
      if (url) URL.revokeObjectURL(url)
      if (!request.signal.aborted) setSpeaking(false)
    }
    stopPlayback.current = () => {
      request.abort()
      audio?.pause()
      retryVoice.current = undefined
      setVoiceError('')
      if (url) URL.revokeObjectURL(url)
      setSpeaking(false)
      setPreparingAudio(false)
    }
    setPreparingAudio(true)
    try {
      const response = await fetch('/api/speech', {
        method:'POST', signal:request.signal,
        headers:{'Content-Type':'application/json', Authorization:'Bearer '+token},
        body:JSON.stringify({text:text.slice(0,1200),language:mode})
      })
      if (!response.ok) throw new Error('Speech service unavailable')
      const clip = await response.blob()
      if (request.signal.aborted) return
      setPreparingAudio(false)
      url = URL.createObjectURL(clip)
      audio = new Audio(url)
      audio.onended = finish
      audio.onerror = () => {
        finish()
        if (!request.signal.aborted) {
          retryVoice.current = () => void speak(text,mode)
          setVoiceError('Genie’s voice could not play.')
        }
      }
      const clipAudio = audio
      async function play() {
        setVoiceError('')
        setSpeaking(true)
        try {
          await clipAudio.play()
        } catch (failure) {
          if (request.signal.aborted) return
          setSpeaking(false)
          if (failure instanceof DOMException && failure.name === 'NotAllowedError') {
            retryVoice.current = () => void play()
            setVoiceError('Tap to hear Genie.')
          } else {
            finish()
            retryVoice.current = () => void speak(text,mode)
            setVoiceError('Genie’s voice could not play.')
          }
        }
      }
      await play()
    } catch {
      finish()
      if (!request.signal.aborted) {
        setPreparingAudio(false)
        retryVoice.current = () => void speak(text,mode)
        setVoiceError('Genie’s voice is temporarily unavailable.')
      }
    }
  }

  function listen() {
    if (listening) return recognition.current?.stop()
    stopPlayback.current?.()
    setError('')
    recognition.current = dictate(setDraft, () => setListening(false), setError, calling ? language : 'en')
    setListening(Boolean(recognition.current))
    if (recognition.current && !calling) setVoice(true)
  }

  function startCall() {
    recognition.current?.cancel()
    setListening(false)
    setDraft('')
    setError('')
    setCallResult(undefined)
    setCallMinimized(false)
    callActive.current = true
    setCalling(true)
    const greeting = greetings[language]
    setCallReply(greeting)
    void speak(greeting,language)
  }

  function changeLanguage(mode: Language) {
    setLanguage(mode)
    localStorage.setItem('twiggy-call-language',mode)
    const line = callResult ? spokenReply(callResult,mode) : greetings[mode]
    setCallReply(line)
    void speak(line,mode)
  }

  function endCall() {
    callActive.current = false
    setCalling(false)
    recognition.current?.cancel()
    setListening(false)
    stopPlayback.current?.()
  }

  function changeLast(patch: (turn: Turn) => Turn) {
    setTurns(old => [...old.slice(0,-1),patch(old[old.length-1])])
  }

  async function send(text: string, selection?: Selection) {
    const question = text.trim()
    if (!question || busy || listening || !token) return
    const isCall = callActive.current
    const spokenChoice = isCall && !selection && /^(?:option |the )?(first|second|third|one|two|three)(?: option| one)?[.! ]*$/i.exec(question)
    const choiceIndex = spokenChoice ? ['first','second','third','one','two','three'].indexOf(spokenChoice[1].toLowerCase()) % 3 : -1
    const dish = choiceIndex >= 0 && callResult?.cart.version === cart?.version ? callResult?.recommendations[choiceIndex] : undefined
    if (spokenChoice && !dish) {
      const line = 'That option isn’t in the current list. Which dish would you like?'
      setCallReply(line)
      void speak(line)
      return
    }
    stopPlayback.current?.()
    setPanel('')
    setMobileCart(false)
    setDraft('')
    setError('')
    setBusy(true)
    setTurns(old => [...old,{question,answer:'',tools:[],status:''}])
    try {
      await chat(token,isCall && /^review (?:my |the )?order[.! ]*$/i.test(question) ? 'preview order' : question,event => {
        if (event.type === 'tool') changeLast(t => ({...t,tools:[...t.tools,{name:event.name,args:event.args}]}))
        if (event.type === 'tool_result') changeLast(t => ({...t,tools:t.tools.map((tool,i) => i === t.tools.length-1 ? {...tool,ok:event.ok,ms:event.ms,result:event.result} : tool)}))
        if (event.type === 'text') changeLast(t => ({...t,answer:t.answer + event.text}))
        if (event.type === 'done') {
          setCart(event.cart)
          if (event.order) setOrder(event.order)
          changeLast(t => ({...t,status:event.status,answer:event.reply,result:event}))
          const line = spokenReply(event, isCall ? language : 'en')
          if (isCall && callActive.current) {
            setCallResult(event)
            setCallReply(line)
            void speak(line)
          } else if (!isCall && voice) void speak(line)
        }
      },dish ? {dish_id:dish.dish_id} : selection)
    } catch (error) {
      setError((error as Error).message)
      if (isCall && callActive.current) setCallReply('I couldn’t finish that. Check your cart before trying again.')
      setCart(await api<Cart>('cart',token).catch(() => cart))
    } finally {
      setBusy(false)
      if (!isCall) input.current?.focus()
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
  const awaiting = last?.result?.confirmation_pending && (preview?.status === 'preview' || preview?.status === 'reconfirm')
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
      {group ? <GroupOrder code={group} token={token}/> : <div className={calling && !callMinimized ? 'workspace call-layout call-'+callSide : 'workspace'}>
        <section className="chat">
          <h1>What are you craving?<span aria-hidden="true" className="rays">✦</span></h1>
          <div className="preferences">
            <button className="pill" disabled={busy && !calling} onClick={()=>calling ? setCallMinimized(!callMinimized) : startCall()}><Phone/>{calling ? (callMinimized ? 'Show call' : 'Minimize call') : 'Phone call'}</button>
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
                <button aria-label="Speak Genie’s reply" aria-pressed={voice} disabled={!turn.result} onClick={() => {
                  setVoice(!voice)
                  if (voice) stopPlayback.current?.()
                  else if (turn.result) void speak(spokenReply(turn.result))
                }}><Volume2 size={21}/></button>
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
          {!calling && voiceError && <p className="hint" role="status">{voiceError} <button type="button" className="pill" onClick={()=>retryVoice.current?.()}>Retry voice</button></p>}
          <form className="composer" onSubmit={e => {e.preventDefault(); send(draft)}}>
            <input ref={input} aria-label="Message Genie" placeholder={listening ? 'Listening…' : 'Ask Genie or change your order…'} maxLength={1000} value={draft} onChange={e => setDraft(e.target.value)}/>
            {listening && <span className="wave" aria-label="Listening">{[0,1,2,3,4].map(i=><i key={i} style={{animationDelay:i*.1+'s'}}/>)}</span>}
            <button type="button" aria-label={listening ? 'Finish speaking' : 'Speak your order'} aria-pressed={listening} disabled={busy} onClick={listen}><Mic size={25}/></button>
            <button type="submit" aria-label="Send message" disabled={!draft.trim() || busy || listening}><ArrowUp size={26}/></button>
          </form>
        </section>
        <aside className={mobileCart ? 'expanded' : ''}>
          <button className="mobile-cart" aria-expanded={mobileCart} onClick={()=>setMobileCart(!mobileCart)}><ShoppingBag/>Your cart · ₹{cart.total}<ChevronDown/></button>
          <section className="cart">
            <h2><ShoppingBag size={21}/>Your cart <span>{cart.items.reduce((sum,item)=>sum+item.quantity,0)}</span></h2>
            {!cart.items.length ? <p className="empty">Your cart is empty.</p> : <>
              {cart.deliveries.map(delivery => <section key={delivery.restaurant_id}>
                <div className="store"><Store/>{delivery.restaurant}<span>{delivery.is_open ? `${delivery.eta_minutes} min` : 'Closed'} · ₹{delivery.subtotal}</span></div>
                {cart.items.filter(item=>item.restaurant_id === delivery.restaurant_id).map(item => <div className="item" key={item.dish_id}>
                <FoodPhoto name={item.name}/><strong>{item.name}</strong>
                <div className="counter">
                  <button disabled={busy} aria-label={'Remove one ' + item.name} onClick={() => editItem(item.dish_id,item.quantity-1)}><Minus size={18}/></button>
                  {item.quantity}
                  <button disabled={busy} aria-label={'Add one ' + item.name} onClick={() => editItem(item.dish_id,item.quantity+1)}><Plus size={18}/></button>
                </div><strong>₹{item.subtotal}</strong>
                </div>)}
              </section>)}
              {cart.shared && <Breakdown items={cart.items}/>}
              <div className="checks"><h3>Order checks</h3>
              <div className="fact"><Store/>Restaurants open{cart.deliveries.every(d=>d.is_open) ? <Check/> : <b>Remove closed restaurant dishes</b>}</div>
              <div className="fact"><Clock/>{cart.deliveries.length > 1 ? 'All dishes arrive within' : 'Delivery'} <b>{cart.eta_minutes} min{cart.rules?.max_eta ? ` / ${cart.rules.max_eta} min` : ''}</b></div>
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
              <button className="primary" disabled={busy || cart.deliveries.some(d=>!d.is_open)} onClick={()=>send(approval === 'Review order' ? 'preview order' : 'yes')}>{approval}<ArrowRight/></button>
              {awaiting && !changed && <p className="hint">Or reply “yes” in chat</p>}
            </>}
          </section>
          {order && <section className="tracking">
            <h2><Bell size={19}/>{order.status === 'CANCELLED' ? 'Order cancelled' : labels[stages.indexOf(order.status)]}</h2>
            <p>{order.cart.items.map(i => i.name).join(', ')} · ₹{order.cart.total}</p>
            {order.status !== 'CANCELLED' && <DeliveryRows deliveries={order.cart.deliveries}/>}
            {order.status !== 'CANCELLED' && <div className="progress">{stages.map((s,i) => <span key={s} className={i <= stages.indexOf(order.status) ? 'active' : ''}/>)}</div>}
            {stages.indexOf(order.status) >= 0 && stages.indexOf(order.status) < 3 && <button disabled={busy} onClick={() => send('cancel order')}>Cancel order</button>}
          </section>}
        </aside>
      {calling && !callMinimized && <section className="call-dock" aria-label="Phone call">
        <div className="call-heading">
          <h2><Phone size={16}/>Phone call</h2>
          <button type="button" className="pill dock-side" onClick={()=>setCallSide(callSide==='right' ? 'left' : 'right')}>Move {callSide==='right' ? 'left' : 'right'}</button>
          <button type="button" className="pill" onClick={()=>setCallMinimized(true)}>Minimize</button>
        </div>
        <div className="voice-call">
          <div className="call-languages" role="group" aria-label="Call language">
            {(['en','hi','hinglish'] as const).map(mode=>
              <button type="button" key={mode} className="pill" aria-pressed={mode===language}
                disabled={busy || listening} onClick={()=>changeLanguage(mode)}>
                {mode==='en' ? 'English' : mode==='hi' ? 'हिंदी' : 'Hinglish'}
              </button>
            )}
          </div>
          <img src="/genie.png" alt=""/>
          <p className="call-status" role="status">{busy ? 'Checking your request…' : listening ? 'Listening…' : speaking ? 'Genie is speaking' : preparingAudio ? 'Preparing voice…' : 'In-app call with Genie'}</p>
          <p aria-live="polite">{callReply}</p>
          {voiceError && <p className="hint" role="status">{voiceError} <button type="button" className="pill" disabled={busy || listening} onClick={()=>retryVoice.current?.()}>Retry voice</button></p>}
          {error && <p className="error" role="alert">{error}</p>}
          <form onSubmit={event=>{event.preventDefault(); void send(draft)}}>
            <label>Transcript<textarea maxLength={1000} rows={3} value={draft} readOnly={listening} onChange={e=>setDraft(e.target.value)} placeholder="Speak or type your next request"/></label>
            <div className="call-actions">
              <button type="button" className="pill" disabled={busy} onClick={listen}><Mic size={16}/>{listening ? 'Done speaking' : 'Talk'}</button>
              <button type="submit" className="pill" disabled={busy || listening || !draft.trim()}>Send</button>
              <button type="button" className="pill end-call" onClick={endCall}><PhoneOff size={16}/>End call</button>
            </div>
          </form>
          {!!callResult?.recommendations.length && <div className="suggestions">
            {callResult.recommendations.map(dish=><button type="button" key={dish.dish_id} className="pill" disabled={busy || listening || cart.version !== callResult.cart.version} onClick={()=>send('Select '+dish.name,{dish_id:dish.dish_id})}>{dish.name} · ₹{dish.price}</button>)}
          </div>}
        </div>
      </section>}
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
        {panel === 'Group order' && (cart.restaurant_id ? <ShareOrder token={token} onInvite={()=>setCart({...cart,shared:true})}/> : <p>{cart.items.length ? 'Start a shared link with dishes from one restaurant.' : 'Add a dish to invite friends to your restaurant.'}</p>)}
        {panel === 'Orders' && <div className="orders">{orders.length ? orders.map(row=><article key={row.order_id}>
          <b>{row.cart.deliveries.map(d=>d.restaurant).join(' + ')} · ₹{row.cart.total}</b>
          <p>{row.cart.items.map(item=>item.name).join(', ')}</p>
          <small>{new Date(row.placed_at*1000).toLocaleString('en-IN')} · {row.status.replaceAll('_',' ')}</small>
          <button disabled={busy || !!cart.items.length} onClick={()=>send('Repeat this order',{order_id:row.order_id})}>Reorder</button>
        </article>) : <p>No orders yet.</p>}</div>}
      </Modal>}
    </>}
  </main>
}

createRoot(document.getElementById('root')!).render(<MotionConfig reducedMotion="user"><GenieApp/></MotionConfig>)

