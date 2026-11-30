/**
 * Быстрое создание контрагента прямо из формы (договор и т.п.): название и БИН.
 * Остальное (тип, контакты, реквизиты) заполняется потом в карточке компании.
 */
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { api, extractApiError } from "@/api/client";
import { FormError } from "@/components/ui";
import { Button } from "@/components/lib/Button";

export function QuickCompanyCreate({
  initialName = "",
  onCreated,
  onCancel,
}: {
  initialName?: string;
  onCreated: (c: { id: number; name: string }) => void;
  onCancel: () => void;
}) {
  const qc = useQueryClient();
  const [name, setName] = useState(initialName);
  const [bin, setBin] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  // Не <form>: блок живёт внутри формы договора, вложенные формы недопустимы
  const create = async () => {
    setErr(null);
    if (name.trim().length < 2) return setErr("Укажите название контрагента");
    if (bin.trim() && !/^\d{12}$/.test(bin.trim())) return setErr("БИН/ИИН — 12 цифр");
    setBusy(true);
    try {
      const { data } = await api.post<{ id: number; name: string }>("/api/companies", {
        name: name.trim(),
        tax_id: bin.trim() || null,
        status: "active",
      });
      qc.invalidateQueries({ queryKey: ["companies"] });
      onCreated({ id: data.id, name: data.name });
    } catch (e) {
      setErr(extractApiError(e).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="space-y-2 rounded-lg border border-brand-200 bg-brand-50/40 p-3 dark:border-brand-500/30 dark:bg-brand-500/5"
      onKeyDown={(e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          create();
        }
      }}
    >
      <div className="text-[12.5px] font-medium">Новый контрагент</div>
      <div className="grid gap-2 sm:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <input
          className="input"
          aria-label="Название контрагента"
          placeholder="Название, например ТОО «Альфа»"
          value={name}
          onChange={(e) => setName(e.target.value)}
          maxLength={200}
          autoFocus
        />
        <input
          className="input"
          aria-label="БИН или ИИН"
          placeholder="БИН/ИИН (необязательно)"
          inputMode="numeric"
          value={bin}
          onChange={(e) => setBin(e.target.value.replace(/\D/g, "").slice(0, 12))}
        />
      </div>
      <FormError msg={err} />
      <div className="flex gap-2">
        <Button size="sm" isLoading={busy} onClick={create}>
          Создать и выбрать
        </Button>
        <Button size="sm" variant="ghost" onClick={onCancel}>
          Отмена
        </Button>
      </div>
    </div>
  );
}
