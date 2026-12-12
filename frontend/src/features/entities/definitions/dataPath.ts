export function entityDataPath(tableName: string, verb: "schema" | "query" | "get") {
  return `/data/v1/entities/${encodeURIComponent(tableName)}/${verb}`;
}
