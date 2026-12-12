// Emission factors and maths for the calculator.
// Ported from the team's "Pakistan carbon footprint quiz" and
// "Pakistan commute carbon calculator" artifacts. All values are kg CO2e.

export const num = (v) => Number(v) || 0

const SOUTH = ['karachi', 'hyd', 'quetta', 'south']

export const CITY = {
  lahore: 'Lahore',
  karachi: 'Karachi',
  isb: 'Islamabad / Rawalpindi',
  pesh: 'Peshawar',
  fsd: 'Faisalabad',
  multan: 'Multan',
  hyd: 'Hyderabad',
  quetta: 'Quetta',
  north: 'Elsewhere in Punjab, KP, AJK or GB',
  south: 'Elsewhere in Sindh or Balochistan',
}

const isFull = (A) => A.scope !== 'direct'

const F = {
  petrol: (A) => 2.31 + (isFull(A) ? 0.6 : 0),
  diesel: (A) => 2.68 + (isFull(A) ? 0.62 : 0),
  grid: (A) => (isFull(A) ? 0.375 : 0.337),
  // per m3: combustion + upstream + distribution leakage
  gas: (A) => 2.07 + (isFull(A) ? 0.35 + (SOUTH.includes(A.city) ? 0.73 : 0.32) : 0),
  lpg: (A) => 2.94 + (isFull(A) ? 0.37 : 0),
}

// vehicle manufacturing, g CO2e per vehicle-km
const EMB = { bike: 8, ebike: 10, small: 33, sedan: 45, hyb: 50, suv: 67, ev: 67, ride: 33, rick: 8, metro: 3, ebus: 5, olmt: 3, wagon: 4, coach: 3, train: 3 }
const emb = (A, k) => (isFull(A) ? (EMB[k] || 0) / 1000 : 0)

const BIKE_KML = { b70: 50, b125: 40, b150: 32 }
const CAR_KG = {
  small: (A) => F.petrol(A) / 17,
  sedan: (A) => F.petrol(A) / 11,
  hyb: (A) => F.petrol(A) / 20,
  suv: (A) => F.diesel(A) / 9,
  ev: (A) => 0.16 * F.grid(A),
}

// kg CO2e per passenger-km
export function modeKg(A, m) {
  switch (m) {
    case 'bike': return F.petrol(A) / (BIKE_KML[A.bikesize] || 50) + emb(A, 'bike')
    case 'ebike': return 0.03 * F.grid(A) + emb(A, 'ebike')
    case 'car': {
      const c = A.cartype || 'sedan'
      return (CAR_KG[c](A) + emb(A, c)) / Math.max(1, num(A.carppl) || 1)
    }
    case 'ride': return (F.petrol(A) / 17 + emb(A, 'ride')) * 1.3
    case 'rick': return (F.petrol(A) / 25 + emb(A, 'rick')) / 2.5
    case 'metro': return (0.6 * F.diesel(A)) / 90 + emb(A, 'metro')
    case 'ebus': return (1.29 * F.grid(A)) / 40 + emb(A, 'ebus')
    case 'olmt': return 0.07 * F.grid(A) + emb(A, 'olmt')
    case 'wagon': return (0.35 * F.diesel(A)) / 30 + emb(A, 'wagon')
    default: return 0
  }
}

const interKg = (A, m) =>
  m === 'coach' ? (0.45 * F.diesel(A)) / 45 + emb(A, 'coach')
    : m === 'train' ? 0.03 * (isFull(A) ? 1.23 : 1) + emb(A, 'train')
      : m === 'car' ? modeKg(A, 'car')
        : 0

export const ROUTES = {
  lhe_isb: ['Lahore to Islamabad', 380],
  lhe_fsd: ['Lahore to Faisalabad', 180],
  lhe_mux: ['Lahore to Multan', 340],
  isb_pew: ['Islamabad to Peshawar', 185],
  khi_hyd: ['Karachi to Hyderabad', 165],
  lhe_khi: ['Lahore to Karachi', 1250],
  other: ['Another route', 0],
}

export const AIRPORTS = {
  LHE: ['Lahore', 31.5216, 74.4036], KHI: ['Karachi', 24.9065, 67.1608], ISB: ['Islamabad', 33.5491, 72.8256],
  PEW: ['Peshawar', 33.9939, 71.5146], MUX: ['Multan', 30.2032, 71.4191], SKT: ['Sialkot', 32.5356, 74.3639],
  LYP: ['Faisalabad', 31.365, 72.9948], UET: ['Quetta', 30.2514, 66.9378],
  DXB: ['Dubai', 25.2532, 55.3657], SHJ: ['Sharjah', 25.3286, 55.5172], AUH: ['Abu Dhabi', 24.433, 54.6511],
  DOH: ['Doha', 25.2731, 51.6081], MCT: ['Muscat', 23.5933, 58.2844], BAH: ['Bahrain', 26.2708, 50.6336],
  KWI: ['Kuwait', 29.2266, 47.9689], RUH: ['Riyadh', 24.9576, 46.6988], JED: ['Jeddah', 21.6796, 39.1565],
  MED: ['Madinah', 24.5534, 39.7051], DMM: ['Dammam', 26.4712, 49.7979], IST: ['Istanbul', 41.2753, 28.7519],
  LHR: ['London', 51.47, -0.4543], MAN: ['Manchester', 53.3537, -2.275], CDG: ['Paris', 49.0097, 2.5479],
  JFK: ['New York', 40.6413, -73.7781], YYZ: ['Toronto', 43.6777, -79.6248], KUL: ['Kuala Lumpur', 2.7456, 101.7099],
  BKK: ['Bangkok', 13.69, 100.7501], PEK: ['Beijing', 40.0799, 116.6031],
}
export const PK_AIRPORTS = ['LHE', 'KHI', 'ISB', 'PEW', 'MUX', 'SKT', 'LYP', 'UET']
export const CABINS = { eco: 'Economy', prem: 'Premium economy', bus: 'Business', first: 'First' }

// UK DESNZ 2025, kg CO2e per passenger-km, incl. 8% routing uplift and 1.7x non-CO2
const FLIGHT = {
  dom: { eco: 0.229, prem: 0.344, bus: 0.344, first: 0.344 },
  sh: { eco: 0.126, prem: 0.158, bus: 0.189, first: 0.261 },
  lh: { eco: 0.117, prem: 0.187, bus: 0.339, first: 0.468 },
}

export function flightDistance(a, b) {
  const p = Math.PI / 180
  const [, la1, lo1] = AIRPORTS[a]
  const [, la2, lo2] = AIRPORTS[b]
  const x = Math.sin(((la2 - la1) * p) / 2) ** 2 + Math.cos(la1 * p) * Math.cos(la2 * p) * Math.sin(((lo2 - lo1) * p) / 2) ** 2
  return 2 * 6371 * Math.asin(Math.sqrt(x))
}

export function flightKg(A, f) {
  if (!AIRPORTS[f.from] || !AIRPORTS[f.to] || f.from === f.to) return 0
  const d = flightDistance(f.from, f.to)
  const band = d < 700 ? 'dom' : d < 3700 ? 'sh' : 'lh'
  const kg = ((d * FLIGHT[band][f.cls]) / (isFull(A) ? 1 : 1.7)) * (f.stop ? 1.25 : 1) * (f.low && f.cls === 'eco' ? 0.9 : 1)
  return kg * (f.ret ? 2 : 1) * Math.max(0, num(f.n))
}

const FOOD = { beef: 60, mutton: 40, chicken: 9.9, egg: 4.7, milk: 2.7, rice: 4.45, base: 1.0 }

// average Pakistani, kg a year by category
export const AVERAGE = { travel: 225, home: 200, food: 845, shopping: 100 }
export const AVERAGE_TOTAL = 1900
export const BUDGET = 2000

const UNC = { ground: 0.15, fl: 0.3, home: 0.2, food: 0.4, shopping: 0.5 }

export function calc(A) {
  const commute = A.mode && A.mode !== 'wfh' ? num(A.km) * 2 * num(A.days) * 52 * modeKg(A, A.mode) : 0
  const local = num(A.lkm) * 52 * modeKg(A, A.lmode || 'walk')
  const rkm = A.route === 'other' ? num(A.rkm) : (ROUTES[A.route] || [0, 0])[1]
  const inter = num(A.inter) * 2 * rkm * interKg(A, A.imode)
  const flights = A.fly === 'yes' ? (A.flights || []).reduce((s, f) => s + flightKg(A, f), 0) : 0

  const hh = Math.max(1, num(A.hh) || 1)
  const solar = num(A.solar)
  const gas = A.cook === 'sui' || A.cook === 'both' ? num(A.gas) * 100 * F.gas(A) * 12 : 0
  const lpg = A.cook === 'lpg' || A.cook === 'both' ? num(A.lpg) * 11.8 * F.lpg(A) * 12 : 0
  const elec = num(A.elec) * 12 * F.grid(A) * (1 - solar) + (isFull(A) && solar ? num(A.elec) * 12 * solar * 0.04 : 0)
  const gen = num(A.gen) * F.petrol(A) * 12
  const home = (elec + gas + lpg + gen) / hh

  const meals = A.beef == null ? 0
    : (num(A.beef) * 0.1 * FOOD.beef + num(A.mutton) * 0.1 * FOOD.mutton + num(A.chicken) * 0.1 * FOOD.chicken
      + num(A.eggs) * 0.06 * FOOD.egg + num(A.milk) * 7 * 0.25 * FOOD.milk + num(A.rice) * 0.15 * FOOD.rice) * 52 + FOOD.base * 365
  const food = meals * (num(A.waste) || 1)

  const shopping = (A.clothes == null ? 0 : num(A.clothes) * 10)
    + (A.phone == null ? 0 : num(A.phone) ? 60 / num(A.phone) : 15)
    + (num(A.gadgets) * 250) / hh

  const ground = commute + local + inter
  const travel = ground + flights
  const total = travel + home + food + shopping
  const sd = Math.sqrt((ground * UNC.ground) ** 2 + (flights * UNC.fl) ** 2 + (home * UNC.home) ** 2 + (food * UNC.food) ** 2 + (shopping * UNC.shopping) ** 2)

  return {
    commute, local, inter, flights, travel,
    elec: elec / hh, gas: (gas + lpg) / hh, gen: gen / hh, home,
    food, shopping, total, lo: Math.max(0, total - sd), hi: total + sd,
  }
}

// The changes that would save this person the most, largest first.
export function levers(A) {
  const c = calc(A)
  const out = []
  const add = (text, saved, cat) => { if (saved > 15) out.push({ text, saved, cat }) }
  const km = A.mode && A.mode !== 'wfh' ? num(A.km) * 2 * num(A.days) * 52 : 0
  if (km && ['bike', 'car', 'ride', 'rick'].includes(A.mode)) add('Switch your commute to an e-bike', c.commute - km * modeKg(A, 'ebike'), 'travel')
  if (A.mode === 'car' && (num(A.carppl) || 1) < 3) add('Share the car so three people travel in it', c.commute - (c.commute * (num(A.carppl) || 1)) / 3, 'travel')
  if (A.fly === 'yes' && A.flights?.length) {
    const sum = (fn) => A.flights.reduce((s, f) => s + flightKg(A, f) - flightKg(A, fn(f)), 0)
    add('Fly economy instead of premium cabins', sum((f) => ({ ...f, cls: 'eco' })), 'travel')
    add('Book direct flights', sum((f) => ({ ...f, stop: false })), 'travel')
    const big = [...A.flights].sort((x, y) => flightKg(A, y) - flightKg(A, x))[0]
    if (num(big.n) > 1) add(`Take one fewer ${AIRPORTS[big.from][0]} to ${AIRPORTS[big.to][0]} trip`, flightKg(A, big) / num(big.n), 'travel')
  }
  if (num(A.inter) > 0 && A.imode === 'car') add('Take the motorway coach between cities', c.inter - (c.inter * interKg(A, 'coach')) / modeKg(A, 'car'), 'travel')
  if (!num(A.solar)) add('Install a small rooftop solar system', c.elec * 0.3 * 0.9, 'home')
  if (num(A.elec) > 200) add('Set ACs to 26 °C and use inverter models', c.elec * 0.2, 'home')
  if (num(A.gen) > 0) add('Replace the generator with battery backup', c.gen * 0.8, 'home')
  const waste = num(A.waste) || 1
  if (num(A.beef) > 0) add('Swap half your beef meals for chicken', num(A.beef) * 0.5 * 0.1 * (FOOD.beef - FOOD.chicken) * 52 * waste, 'food')
  if (num(A.milk) >= 3) add('Have one fewer glass of milk or chai a day', 7 * 0.25 * FOOD.milk * 52 * waste, 'food')
  if (waste > 1) add('Cut food waste to almost nothing', c.food - c.food / waste, 'food')
  if (num(A.phone) === 1 || num(A.phone) === 2) add('Keep your phone for four years', 60 / num(A.phone) - 15, 'shopping')
  if (num(A.clothes) >= 30) add('Buy half as many new clothes', num(A.clothes) * 5, 'shopping')
  return out.sort((x, y) => y.saved - x.saved)
}

export const fmt = (kg) => (kg >= 1000 ? `${(kg / 1000).toFixed(2)} t` : `${Math.round(kg)} kg`)

// ---------------------------------------------------------------------------
// Commute comparison (fuel and electricity used only, no manufacturing)
// fuel prices: OGRA revision of 11 Dec 2026, Rs per litre; electricity Rs per kWh
const PRICE = { petrol: 315, diesel: 332, elec: 60 }
const BURN = { petrol: 2.31, diesel: 2.68, elec: 0.34 }

// q = litres or kWh per vehicle-km, share = people per vehicle
export const COMMUTE = [
  { id: 'walk', n: 'Walk or cycle', q: 0, share: 1, own: true },
  { id: 'ebike', n: 'Electric bike', e: 'elec', q: 0.03, share: 1, own: true },
  { id: 'ebus', n: 'Electric bus', e: 'elec', q: 1.29, share: 40 },
  { id: 'metro', n: 'Metro Bus', e: 'diesel', q: 0.6, share: 90 },
  { id: 'olmt', n: 'Orange Line train', e: 'elec', q: 0.07, share: 1 },
  { id: 'cbus', n: 'City bus or wagon', e: 'diesel', q: 0.35, share: 30 },
  { id: 'rick', n: 'Rickshaw', e: 'petrol', q: 1 / 25, share: 2.5 },
  { id: 'cd70', n: 'Motorbike, 70cc', e: 'petrol', q: 1 / 50, share: 1, own: true },
  { id: 'm125', n: 'Motorbike, 125cc', e: 'petrol', q: 1 / 40, share: 1, own: true },
  { id: 'ev', n: 'Electric car', e: 'elec', q: 0.16, share: 1, own: true },
  { id: 'hyb', n: 'Hybrid car', e: 'petrol', q: 1 / 20, share: 1, own: true },
  { id: 'small', n: 'Small car', e: 'petrol', q: 1 / 17, share: 1, own: true },
  { id: 'sedan', n: 'Sedan', e: 'petrol', q: 1 / 11, share: 1, own: true },
  { id: 'suv', n: 'Diesel SUV', e: 'diesel', q: 1 / 9, share: 1, own: true },
]

export function commuteRow(m, km, days) {
  const year = km * 2 * days * 52
  const per = m.e ? (m.q * BURN[m.e]) / m.share : 0
  return { ...m, perKm: per * 1000, year: year * per, rupees: m.own && m.e ? (year * m.q * PRICE[m.e]) / 12 : m.own ? 0 : null }
}
