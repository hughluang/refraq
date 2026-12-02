/**
 * Fallback for unmatched /console/* paths so Next.js stays inside ConsoleLayout.
 * PageCanAccess renders the in-shell not-found state for unregistered paths.
 */
export default function ConsoleNotFoundPage() {
  return null;
}
