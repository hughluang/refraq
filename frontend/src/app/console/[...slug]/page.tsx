import { notFound } from "next/navigation";

/** Unmatched /console paths enter this layout and return a real 404. */
export default function UnregisteredConsolePage() {
  notFound();
}
