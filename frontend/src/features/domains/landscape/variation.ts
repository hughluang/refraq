export function variation(id: string, channel: string): number {
  let value = 2166136261;
  const str = `${id}/${channel}`;
  for (let i = 0; i < str.length; i++) {
    value = Math.imul(value ^ str.charCodeAt(i), 16777619);
  }
  value = Math.imul(value ^ (value >>> 16), 0x45d9f3b);
  return ((value ^ (value >>> 16)) >>> 0) / 4294967296;
}
