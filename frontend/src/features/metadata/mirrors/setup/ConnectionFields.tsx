"use client";

import { FileInput } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useRef, useState } from "react";
import { TextField } from "@/components/form/TextField";
import type { Fields } from "./setupModel";

export function PemInput({ label, onValue, caOnly }: {label: string; caOnly?: boolean; onValue: (value: string) => void}) {
  const t = useTranslate();
  const request = useRef(0);
  useEffect(() => () => { request.current++; }, []);
  const [invalid, setInvalid] = useState(false);
  return <FileInput clearable accept={caOnly ? ".pem,.crt,.cer" : ".pem,.crt,.key,.cer,.pub"} label={label} placeholder={t("mirrorConfig.choose")}
    error={invalid ? t(caOnly ? "problems.MIRROR_CA_INVALID" : "mirrorConfig.badFile") : undefined}
    onChange={async file => {
      const token = ++request.current;
      onValue(file ? "pending" : "");
      setInvalid(false);
      if (!file) return;
      try {
        if (file.size > 65536) throw new Error();
        const text = await file.text();
        if (caOnly && (!text.startsWith("-----BEGIN CERTIFICATE-----") || text.includes("PRIVATE KEY"))) throw new Error();
        if (!text.startsWith("-----BEGIN ")) throw new Error();
        if (request.current === token) onValue(text);
      } catch { if (request.current === token) setInvalid(true); }
    }} />;
}

export function ClientFields({ value, change }: {
  value: Fields; change: (key: string, text: string) => void;
}) {
  const t = useTranslate();
  return <>
    {["cert", "key"].map(field =>
      <PemInput key={field} label={t("mirrorConfig." + field)} onValue={text => change(field, text)} />)}
    {/ENCRYPTED PRIVATE KEY|Proc-Type:\s*4,ENCRYPTED/i.test(value.key ?? "") && <TextField editable required label={t("mirrorConfig.keyPassword")} type="password" autoComplete="new-password"
      value={value.key_password ?? ""} onChange={e => change("key_password", e.currentTarget.value)} />}
  </>;
}
