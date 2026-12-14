/** Label for a stored User id on a display surface. A missing User stays the id. */
export function userAttributeLabel(input: {
  id: string;
  account?: string | null;
  display_name?: string | null;
}): string {
  const account = input.account?.trim() ?? "";
  const displayName = input.display_name?.trim() ?? "";
  if (displayName && account && displayName !== account) {
    return `${displayName} (${account})`;
  }
  return displayName || account || input.id;
}

type DisplaySubject = {
  type: string;
  id: string;
  display_name?: string | null;
  account?: string | null;
  missing?: boolean;
};

export function subjectLabel(t: (key: string) => string, subject: DisplaySubject): string {
  if (subject.missing) return `${t("recordPicker.missing")} (${subject.id})`;
  if (subject.type !== "user") return subject.display_name?.trim() || subject.id;
  return userAttributeLabel(subject);
}
