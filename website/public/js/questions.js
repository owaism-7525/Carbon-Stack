import { CITY } from './footprint.js'

// [value, label, note]
const o = (v, n, s) => ({ v, n, s })

const MODES = [
  o('walk', 'Walk or cycle'),
  o('bike', 'Motorbike', 'CD70, 125 and similar'),
  o('ebike', 'Electric bike', 'Evee, Jolta, Yadea'),
  o('car', 'Car', 'Driving or being driven'),
  o('ride', 'Ride-hailing', 'Careem, inDrive, Uber'),
  o('rick', 'Rickshaw or Qingqi'),
  o('metro', 'Metro Bus / BRT'),
  o('ebus', 'Electric bus'),
  o('olmt', 'Orange Line train'),
  o('wagon', 'Van, wagon or bus'),
]

export const CATEGORIES = [
  {
    id: 'travel',
    name: 'Travel',
    line: 'Commute, trips and flights',
    image: '/media/island-travel.jpg',
    questions: [
      { id: 'mode', q: 'How do you get to work or campus?', hint: 'Pick the one you use for most of the distance.', opts: [...MODES, o('wfh', 'I stay home')], why: 'Travel is the part of your footprint you can change most easily.' },
      { id: 'bikesize', if: (A) => A.mode === 'bike', q: 'What size is the motorbike?', opts: [o('b70', '70cc', 'About 50 km per litre'), o('b125', '100 to 125cc', 'About 40 km per litre'), o('b150', '150cc or more', 'About 32 km per litre')], why: 'A healthy CD70 does about 50 km per litre in traffic, not the 70 on the showroom sticker.' },
      { id: 'cartype', if: (A) => A.mode === 'car', q: 'What kind of car is it?', opts: [o('small', 'Small', 'Alto, Cultus, Mira'), o('sedan', 'Sedan', 'City, Corolla, Civic'), o('hyb', 'Hybrid', 'Aqua, Prius'), o('suv', 'SUV or pickup', 'Fortuner, Hilux'), o('ev', 'Electric', 'BYD, MG')], why: 'Each litre of petrol releases 2.31 kg of CO₂ at the tailpipe.' },
      { id: 'carppl', if: (A) => A.mode === 'car', q: 'How many people ride in it, with you?', opts: [o(1, 'Just me'), o(2, '2 people'), o(3, '3 people'), o(4, '4 or more')], why: 'Emissions are split between everyone inside. Two more people cut your share by two thirds.' },
      { id: 'km', type: 'km', if: (A) => A.mode && A.mode !== 'wfh', q: 'How far is it, one way?', hint: 'Drag the marker or type the distance.', ok: (A) => Number(A.km) > 0, why: '10 km each way, six days a week, adds up to about 6,200 km a year.' },
      { id: 'days', if: (A) => A.mode && A.mode !== 'wfh', q: 'How many days a week?', opts: [1, 2, 3, 4, 5, 6, 7].map((d) => o(d, d === 7 ? 'Every day' : `${d} day${d > 1 ? 's' : ''}`)), why: 'A day at home is a day of zero-emission commuting.' },
      { id: 'lmode', q: 'How do you get around for errands and visits?', opts: MODES, why: 'Errands, family visits and outings often add as many kilometres as the commute.' },
      { id: 'lkm', q: 'How far does that add up to in a week?', opts: [o(0, 'Hardly at all'), o(20, 'About 20 km'), o(50, 'About 50 km'), o(100, 'About 100 km'), o(200, '200 km or more')] },
      { id: 'inter', q: 'How many return trips between cities a year?', hint: 'By road or rail. Flights come next.', opts: [o(0, 'None'), o(2, '1 to 2'), o(4, '3 to 5'), o(9, '6 to 12'), o(20, 'More than 12')], why: 'A motorway coach emits about a sixth of driving a sedan alone.' },
      { id: 'imode', if: (A) => Number(A.inter) > 0, q: 'How do you usually make that trip?', opts: [o('coach', 'Motorway coach', 'Daewoo, Faisal Movers'), o('train', 'Pakistan Railways'), o('car', 'Car')] },
      { id: 'route', type: 'route', if: (A) => Number(A.inter) > 0, q: 'Which route is it?', ok: (A) => A.route && (A.route !== 'other' || Number(A.rkm) > 0) },
      { id: 'fly', q: 'Any flights in the last 12 months?', hint: 'Umrah, family, study, work or holidays.', opts: [o('yes', 'Yes'), o('no', 'No')], why: 'One return flight to Dubai emits roughly as much as a year of CD70 commuting.' },
      { id: 'flights', type: 'flights', if: (A) => A.fly === 'yes', q: 'Add your flights', ok: (A) => A.flights?.length > 0 },
    ],
  },
  {
    id: 'home',
    name: 'Home',
    line: 'Electricity, gas and backup',
    image: '/media/island-home.jpg',
    questions: [
      { id: 'city', q: 'Where do you live?', opts: Object.entries(CITY).map(([v, n]) => o(v, n)), why: 'Your city decides your gas company. Some lose more gas to leaks than others, and that counts.' },
      { id: 'hh', q: 'How many people live at home, with you?', opts: [o(1, 'Just me'), o(2, '2 people'), o(3.5, '3 to 4'), o(5.5, '5 to 6'), o(8, '7 or more')], why: 'Home energy is shared, so your part is the total divided by everyone there.' },
      { id: 'elec', type: 'elec', q: 'How many electricity units in a typical month?', hint: 'Look for "Units consumed" on the bill.', ok: (A) => Number(A.elec) > 0, opts: [o(75, 'Under 100'), o(150, '100 to 200'), o(250, '200 to 300'), o(400, '300 to 500', 'One AC in summer'), o(650, '500 to 800', 'Several ACs'), o(1000, 'Over 800')] },
      { id: 'solar', q: 'Do you have solar panels?', opts: [o(0, 'No solar'), o(0.3, 'Small system', 'Covers about a third'), o(0.6, 'Medium system', 'Covers most daytime use'), o(0.85, 'Large system', 'Covers nearly everything')], why: 'Making the panels adds only about 0.04 kg per unit over their life.' },
      { id: 'cook', q: 'What do you cook and heat with?', opts: [o('sui', 'Sui gas'), o('lpg', 'LPG cylinders'), o('both', 'Sui gas and LPG'), o('wood', 'Wood or dung'), o('elec', 'Electricity only')] },
      { id: 'gas', if: (A) => A.cook === 'sui' || A.cook === 'both', q: 'How much Sui gas in an average month?', hint: 'The bill shows it in hm³.', opts: [o(0.4, 'About 0.4 hm³', 'Cooking only'), o(0.9, 'About 0.9 hm³', 'Cooking and geyser'), o(1.5, 'About 1.5 hm³', 'Plus a winter heater'), o(2.5, '2.5 hm³ or more', 'Several heaters')] },
      { id: 'lpg', if: (A) => A.cook === 'lpg' || A.cook === 'both', q: 'How many 11.8 kg cylinders a month?', opts: [o(0.5, 'Half'), o(1, 'One'), o(2, 'Two'), o(3, 'Three or more')], why: 'One cylinder is about 35 to 39 kg of CO₂e.' },
      { id: 'gen', q: 'How much fuel does your generator use a month?', opts: [o(0, 'No generator', 'Or UPS only'), o(10, 'About 10 litres'), o(30, 'About 30 litres'), o(80, '80 litres or more')], why: 'A generator emits roughly three times as much per unit as the grid.' },
    ],
  },
  {
    id: 'food',
    name: 'Food',
    line: 'Meat, dairy, rice and waste',
    image: '/media/island-food.jpg',
    questions: [
      { id: 'beef', q: 'How often do you eat beef?', hint: 'Nihari, qeema, karahi, burgers.', opts: [o(0, 'Never'), o(1, 'Once a week'), o(2, '2 to 3 times'), o(4, '4 to 6 times'), o(7, 'Every day')], why: 'Beef is the most carbon-heavy food here, at about 60 kg of CO₂e per kg.' },
      { id: 'mutton', q: 'And mutton or goat?', opts: [o(0, 'Never'), o(0.5, 'A few times a month'), o(1, 'Once a week'), o(3, '2 to 4 times a week'), o(6, 'Most days')] },
      { id: 'chicken', q: 'How often do you eat chicken?', opts: [o(0, 'Never'), o(2, '1 to 2 times a week'), o(4, '3 to 5 times'), o(7, 'Once a day'), o(12, 'More than once a day')], why: 'Swapping beef for chicken cuts that meal by over 80%.' },
      { id: 'milk', q: 'Glasses of milk, chai, lassi or dahi a day?', opts: [o(0, 'None'), o(1, 'One'), o(2, 'Two'), o(3, 'Three'), o(5, 'Four or more')], why: 'Dairy is a large and often forgotten part of food emissions.' },
      { id: 'eggs', q: 'How many eggs a week?', opts: [o(0, 'None'), o(3, '2 to 4'), o(7, 'About one a day'), o(14, 'Two a day or more')] },
      { id: 'rice', q: 'How many rice meals a week?', hint: 'Biryani, pulao, daal chawal.', opts: [o(0, 'Rarely'), o(2, '1 to 2'), o(4, '3 to 5'), o(7, 'Daily'), o(12, 'More than once a day')], why: 'Flooded paddy fields release methane.' },
      { id: 'waste', q: 'How much food gets thrown away?', opts: [o(1, 'Almost none'), o(1.1, 'Some leftovers'), o(1.25, 'Quite a lot')] },
    ],
  },
  {
    id: 'shopping',
    name: 'Shopping',
    line: 'Clothes, phones and appliances',
    image: '/media/island-shopping.jpg',
    questions: [
      { id: 'clothes', q: 'How many new clothes a year?', hint: 'Count shoes, wedding and Eid outfits.', opts: [o(5, 'Under 10'), o(15, '10 to 20'), o(30, '20 to 40'), o(60, 'More than 40')] },
      { id: 'phone', q: 'How often do you buy a new phone?', opts: [o(1, 'Every year'), o(2, 'Every 2 years'), o(3, 'Every 3 to 4 years'), o(5, '5 years or more'), o(0, 'Only second-hand')], why: "Most of a phone's footprint comes from making it, so keeping it longer is the biggest saving." },
      { id: 'gadgets', q: 'Large appliances bought at home last year?', hint: 'Laptop, TV, AC, fridge, washing machine.', opts: [o(0, 'None'), o(1, 'One'), o(2, 'Two'), o(4, 'Three or more')] },
    ],
  },
]

export const visible = (cat, A) => cat.questions.filter((q) => !q.if || q.if(A))
export const answered = (q, A) => (q.ok ? !!q.ok(A) : A[q.id] != null)
export const isDone = (cat, A) => visible(cat, A).every((q) => answered(q, A))
