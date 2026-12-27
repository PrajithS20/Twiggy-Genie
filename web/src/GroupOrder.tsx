import { useState, useEffect } from 'react'
import { Users, Copy } from 'lucide-react'
import { api, type Dish, type Item } from './api'
import { Breakdown } from './ui'

type Menu = {restaurant: string; total: number; budget:number; items:Item[]; version:number; dishes: Dish[]; contributors: string[]}

export function GroupOrder({token,code}: {token:string;code:string}) {
  const [menu, setMenu] = useState<Menu>()
  const [message,setMessage] = useState('')
  const [busy,setBusy] = useState(false)
  const [name,setName] = useState('')
  async function refresh() {
    try {
      const updated = await api<Menu>('groups/' + code, token)
      setMenu(old=>old && old.version > updated.version ? old : updated)
    } catch (e) {
      setMenu(undefined)
      setMessage((e as Error).message)
    }
  }

  useEffect(() => {
    void refresh()
    const timer = window.setInterval(refresh, 2000)
    return ()=>window.clearInterval(timer)
  },[token,code])

  async function add(dish: Dish) {
    setBusy(true)
    try {
      await api('groups/'+code+'/items', token, {dish_id:dish.dish_id,quantity:1,name})
      setMessage('Added ' + dish.name + ' to the group order.')
    } catch (e) {
      setMessage((e as Error).message)
    } finally {
      await refresh()
      setBusy(false)
    }
  }

  return <section className="group">
    <h2><Users size={20}/> Join a group order</h2>
    <label>Your name<input value={name} maxLength={40} onChange={event => setName(event.target.value)} placeholder="Name for the host"/></label>
    {menu && <><p>{menu.restaurant} · Group total ₹{menu.total} / ₹{menu.budget}. The host will review and place the order.</p>
      <progress value={menu.total} max={menu.budget} aria-label="Shared budget"/>
      <Breakdown items={menu.items}/></>}
    {message && <p role="status">{message}</p>}
    {menu && !menu.dishes.length && <p>No more dishes fit the group budget and your preferences.</p>}
    {menu?.dishes.map(dish => <div className="choice" key={dish.dish_id}>
      <span>{dish.name} · ₹{dish.price}</span><button disabled={busy || !name.trim()} onClick={() => add(dish)}>Add one</button>
    </div>)}
    <a href="/">Return to your own cart</a>
  </section>
}

export function ShareOrder({token, onInvite}: {token:string; onInvite:()=>void}) {
  const [link,setLink] = useState('')
  const [message,setMessage] = useState('')
  async function invite() {
    try {
      const invite = await api<{code:string}>('groups',token,{})
      setLink(window.location.origin + '/#group=' + invite.code)
      onInvite()
    } catch (e) {setMessage((e as Error).message)}
  }

  return <div className="share">
    {!link ? <button onClick={invite}><Users size={16}/>Invite friends</button> : <>
      <label>Group link · expires in an hour<input readOnly value={link} onFocus={e => e.target.select()}/></label>
      <button onClick={async () => {
        try { await navigator.clipboard.writeText(link); setMessage('Copied') }
        catch {setMessage('Select the link above to copy it.')}
      }}><Copy size={16}/>Copy link</button>
    </>}
    {message && <p role="status">{message}</p>}
  </div>
}
