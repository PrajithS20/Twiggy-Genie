import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { ArrowUp, Bell, ChevronDown, Clock, Leaf, LogOut, MapPin, Mic, Minus, Plus, ShoppingBag, Sparkles, Utensils, Volume2, X } from 'lucide-react'
import '@fontsource-variable/dm-sans/wght.css'
import { api, chat, track, type Cart, type Order, type Profile } from './api'
import { GroupOrder, ShareOrder } from './GroupOrder'
import { ProfileForm } from './ProfileForm'
import './style.css'

type Turn = { question: string; answer: string; tools: string[]; status: string; preview?: Cart }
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
  const [cart, setCart] = useState<Cart>()
  const [order, setOrder] = useState<Order>()
  const [turns, setTurns] = useState<Turn[]>([])
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [editing, setEditing] = useState(false)
  const [listening, setListening] = useState(false)
  const [voice, setVoice] = useState(false)
  const recognition = useRef<Recognition | null>(null)
  const history = useRef<HTMLDivElement>(null)
  const input = useRef<HTMLInputElement>(null)
  const dialog = useRef<HTMLDialogElement>(null)

  function signOut() {
    sessionStorage.removeItem('twiggy-token')
    window.speechSynthesis?.cancel()
    recognition.current?.stop()
    setToken('')
    setTurns([])
    setOrder(undefined)
    setCart(undefined)
    setProfile(undefined)
    setEditing(false)
  }

  async function load(key: string) {
    const [p,c] = await Promise.all([api<Profile>('profile',key),api<Cart>('cart',key)])
    setProfile(p)
    setCart(c)
    sessionStorage.setItem('twiggy-token',key)
    setToken(key)
    setEditing(false)
    setError('')
  }

  useEffect(() => {
    if (token) load(token).catch(() => {signOut(); setError('Please sign in again.')})
  }, [token])

  useEffect(() => {
    if (editing) dialog.current?.showModal()
  }, [editing])

  useEffect(() => {
    if (history.current) history.current.scrollTop = history.current.scrollHeight
  }, [turns])

  useEffect(() => {
    if (!order || ['CANCELLED','DELIVERED'].includes(order.status)) return
    const controller = new AbortController()
    track(token,order.order_id,controller.signal,setOrder).catch(() => {
      if (!controller.signal.aborted) setError('Unable to refresh delivery status. Ask Genie to track your order.')
    })
    return () => controller.abort()
  }, [order?.order_id,token])

  useEffect(() => {
    if (!token || group || busy) return
    let active = true
    const timer = window.setInterval(() => {
      api<Cart>('cart',token).then(current => { if (active) setCart(current) })
        .catch(() => { if (active) setError('Could not refresh cart.') })
    }, 5000)
    return () => { active = false; window.clearInterval(timer) }
  }, [token,busy])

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

  async function send(text: string) {
    const question = text.trim()
    if (!question || busy || !token) return
    setDraft('')
    setError('')
    setBusy(true)
    setTurns(old => [...old,{question,answer:'',tools:[],status:''}])
    try {
      await chat(token,question,event => {
        if (event.type === 'tool') changeLast(t => ({...t,tools:[...t.tools,event.name]}))
        if (event.type === 'text') changeLast(t => ({...t,answer:t.answer + event.text}))
        if (event.type === 'done') {
          setCart(event.cart)
          if (event.order) setOrder(event.order)
          changeLast(t => ({...t,status:event.status,answer:event.reply,preview:event.cart}))
          if (voice) speak(event.reply)
        }
      })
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
  const awaiting = last?.status === 'preview' || last?.status === 'reconfirm'
  const changed = awaiting && JSON.stringify(last?.preview?.items) !== JSON.stringify(cart?.items)
  const prompts = ['Spicy food under ₹300', mealSuggestion(), 'Something sweet under ₹150']
  return <main>
    <header>
      <div className="brand"><span><Utensils size={21}/></span>Twiggy <b>Genie</b></div>
      {profile && <div className="account">
        <button disabled={busy} onClick={() => setEditing(true)}><MapPin size={16}/>{profile.city}<ChevronDown size={14}/></button>
        <button className="icon" disabled={busy} onClick={signOut} aria-label="Sign out" title="Sign out"><LogOut size={19}/></button>
      </div>}
    </header>
    <section className="banner">
      <h1>What are you<br/>craving today?</h1>
      <p>Tell Genie your tastes, budget and timing.</p>
    </section>
    {error && <p className="error" role="alert">{error}</p>}
    {!profile || !cart ? <ProfileForm token="" onSave={load}/> : <>
      {group ? <GroupOrder code={group} token={token}/> : <div className="workspace">
        <section className="chat">
          <div className="panel-title"><h2><Sparkles size={20}/> Genie</h2>
            <button className="icon" aria-label="Read replies aloud" aria-pressed={voice} onClick={() => {setVoice(!voice); if(voice) window.speechSynthesis?.cancel()}}><Volume2 size={18}/></button>
          </div>
          <div className="history" ref={history} role="log">
            {!turns.length && <div className="intro">
              <h3>What sounds good?</h3>
              <div className="suggestions">{prompts.map(prompt => <button key={prompt} onClick={() => send(prompt)} disabled={busy}>{prompt}</button>)}</div>
              <button className="usual" onClick={() => send('My usual')} disabled={busy}>Repeat my last order</button>
            </div>}
            {turns.map((turn,i) => <div key={i} className="turn">
              <p className="question">{turn.question}</p>
              <details><summary>{turn.tools.length} tool calls</summary>{turn.tools.map((name,n) => <span key={n}>{name.replaceAll('_',' ')}</span>)}</details>
              <div className="reply">{turn.answer || (busy && i === turns.length-1 ? 'Checking…' : '')}</div>
              {i === turns.length-1 && changed && !busy && <div className="approval">
                <button className="primary" onClick={() => send('preview order')}>Cart changed · Review again</button>
              </div>}
              {i === turns.length-1 && awaiting && !changed && !busy && <div className="approval">
                <button className="primary" onClick={() => send('yes')}>{turn.status === 'reconfirm' ? 'Confirm again' : 'Yes, place order'}</button>
                <button onClick={() => send('no')}>Not now</button>
              </div>}
            </div>)}
          </div>
          <form className="composer" onSubmit={e => {e.preventDefault(); send(draft)}}>
            <button type="button" aria-label="Speak your order" aria-pressed={listening} disabled={busy} onClick={listen}><Mic size={20}/></button>
            <input ref={input} aria-label="Message Genie" placeholder={listening ? 'Listening…' : 'Ask for a dish or change your order…'} maxLength={1000} value={draft} onChange={e => setDraft(e.target.value)}/>
            <button type="submit" aria-label="Send message" disabled={!draft.trim() || busy}><ArrowUp size={21}/></button>
          </form>
        </section>
        <aside>
          <section className="cart">
            <div className="panel-title"><h2><ShoppingBag size={20}/> Your cart</h2><span>₹{cart.budget} budget</span></div>
            <div className="diet"><Leaf size={15}/>{profile.diet === 'veg' ? 'Vegetarian' : profile.diet} {profile.allergens.length > 0 && '· No ' + profile.allergens.join(', ').replaceAll('_',' ')}</div>
            {!cart.items.length ? <p className="empty">Your cart is empty.</p> : <>
              {cart.items.map(item => <div className="item" key={item.dish_id}>
                <strong>{item.name}</strong><strong>₹{item.subtotal}</strong>
                <div className="counter">
                  <button disabled={busy} aria-label={'Remove one ' + item.name} onClick={() => editItem(item.dish_id,item.quantity-1)}><Minus size={14}/></button>
                  {item.quantity}
                  <button disabled={busy} aria-label={'Add one ' + item.name} onClick={() => editItem(item.dish_id,item.quantity+1)}><Plus size={14}/></button>
                </div>
              </div>)}
              <div className="total"><span><Clock size={17}/>{cart.eta_minutes} min</span><b>₹{cart.total}</b></div>
              <button className="primary" disabled={busy} onClick={() => send('preview order')}>Review order</button>
              <ShareOrder token={token}/>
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
      {editing && <dialog ref={dialog} onClose={() => setEditing(false)}><button className="close" aria-label="Close preferences" onClick={() => setEditing(false)}><X size={21}/></button>
        <ProfileForm profile={profile} token={token} onSave={load}/>
      </dialog>}
    </>}
  </main>
}

createRoot(document.getElementById('root')!).render(<GenieApp/>)
