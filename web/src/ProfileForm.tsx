import { useState, type FormEvent } from 'react'
import { api, type Profile } from './api'

const initial: Profile = { city: 'Bengaluru', diet: 'veg', budget: 500, address: '', allergens: [] }
const cities = ['Bengaluru', 'Chennai', 'Delhi', 'Hyderabad', 'Mumbai', 'Pune']
const allergies = ['peanut', 'tree_nut', 'dairy', 'soy', 'gluten', 'egg', 'shellfish']

export function ProfileForm({token, profile, onSave}: {token: string; profile?: Profile; onSave: (token: string) => void}) {
  const [mode, setMode] = useState(token ? 'profile' : 'guest')
  const [values, setValues] = useState(profile || initial)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const credentials = {email: data.get('email'), password: data.get('password')}
    setBusy(true)
    setError('')
    try {
      if (mode === 'profile') {
        await api('profile', token, values, 'PUT')
        onSave(token)
      } else {
        const route = mode === 'guest' ? 'eval/token' : 'auth/' + mode
        const body = mode === 'guest' ? values : mode === 'login' ? credentials : {...credentials, profile: values}
        const result = await api<{token: string}>(route, '', body)
        onSave(result.token)
      }
    } catch (error) {
      setError((error as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return <form onSubmit={submit} className="profile-form">
    <h2>{mode === 'profile' ? 'Your food preferences' : 'Start an order'}</h2>
    {!token && <div className="tabs">{[['guest','Try as guest'],['login','Log in'],['signup','Sign up']].map(([id,label]) =>
      <button key={id} type="button" aria-pressed={mode === id} onClick={() => {setMode(id); setError('')}}>{label}</button>)}</div>}
    {(mode === 'login' || mode === 'signup') && <>
      <label>Email<input name="email" type="email" required autoComplete="email" /></label>
      <label>Password<input name="password" type="password" minLength={8} required autoComplete={mode === 'login' ? 'current-password' : 'new-password'} /></label>
    </>}
    {mode !== 'login' && <>
      <div className="pair">
        <label>City<select value={values.city} onChange={e => setValues({...values, city:e.target.value,lat:null,lng:null})}>
          {cities.map(city => <option key={city}>{city}</option>)}
        </select></label>
        <label>Diet<select value={values.diet} onChange={e => setValues({...values,diet:e.target.value})}>
          <option value="veg">Vegetarian</option><option value="jain">Jain</option>
          <option value="eggetarian">Eggetarian</option><option value="nonveg">Non-vegetarian</option>
        </select></label>
      </div>
      <div className="pair">
        <label>Delivery address<input value={values.address} placeholder="Street or area" required={mode === 'signup'} onChange={e => setValues({...values,address:e.target.value,lat:null,lng:null})} /></label>
        <label>Budget (₹)<input type="number" min={1} max={1000000} value={values.budget || ''} required onChange={e => setValues({...values,budget:Number(e.target.value)})} /></label>
      </div>
      <button type="button" className="location" onClick={() => navigator.geolocation?.getCurrentPosition(({coords}) =>
        setValues(v => ({...v,lat:coords.latitude,lng:coords.longitude})), () => setError('Location unavailable. Using the city centre for estimates.'))}>
        {values.lat != null ? 'Location set for delivery estimates' : 'Use my location for a more accurate ETA'}
      </button>
      <fieldset><legend>Allergens to avoid</legend><div className="chips">{allergies.map(a =>
        <label key={a}><input type="checkbox" checked={values.allergens.includes(a)} onChange={e => setValues({...values,allergens:e.target.checked ? [...values.allergens,a] : values.allergens.filter(item=>item!==a)})} />{a.replace('_',' ')}</label>
      )}</div></fieldset>
    </>}
    {mode === 'profile' && <label className="memory-toggle"><input type="checkbox" checked={values.memory !== false} onChange={e=>setValues({...values,memory:e.target.checked})}/> Use past orders for personalised suggestions</label>}
    {error && <p className="error" role="alert">{error}</p>}
    <button className="primary" disabled={busy}>{busy ? 'Please wait…' : mode === 'profile' ? 'Save preferences' : mode === 'signup' ? 'Create account' : mode === 'login' ? 'Log in' : 'Continue to Genie'}</button>
  </form>
}
