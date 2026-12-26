export const date = (day: string) => new Date(day).toLocaleDateString('en-IN', {
  day: 'numeric', month: 'short', year: 'numeric', timeZone: 'Asia/Kolkata',
})
export const checked = (at: string) => date(at) + ' · ' + new Date(at).toLocaleTimeString('en-IN', {
  hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Kolkata',
}) + ' IST'
export function rupees(value: string) {
  const paise = BigInt(value)
  const fraction = paise % 100n
  return '₹' + (paise / 100n).toLocaleString('en-IN') + (fraction ? '.' + String(fraction).padStart(2, '0') : '')
}
