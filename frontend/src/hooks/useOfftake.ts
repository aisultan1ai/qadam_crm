import { useQuery } from "@tanstack/react-query";

import { api } from "@/api/client";

/** Ключ стадии: у компании свои стадии (настройки offtake); «signed» и «refused» есть всегда. */
export type OfftakeStage = string;

export type OfftakeStageDef = {
  key: OfftakeStage;
  label: string;
  probability: number;
  /** open — рабочая стадия; won — «Подписан»; lost — «Отказ» */
  kind: "open" | "won" | "lost";
  /** Документ для входа в стадию и все следующие */
  doc_kind: string | null;
  /** block — без документа нельзя; warn — можно, но контракт подсвечивается */
  doc_mode: "block" | "warn";
  deals_count: number;
};

/** Документ, которого не хватает по правилам стадий (подсветка «Нет NDA»). */
export type MissingDoc = { kind: string; label: string; stage: string; mode: "block" | "warn" };

/** Стадии, с которых можно начать новый контракт: рабочие стадии до первой, где документ обязателен. */
export function startStages(stages: OfftakeStageDef[]): OfftakeStageDef[] {
  const open = stages.filter((s) => s.kind === "open");
  const firstBlock = open.findIndex((s) => s.doc_kind && s.doc_mode === "block");
  return firstBlock < 0 ? open : open.slice(0, Math.max(1, firstBlock));
}

export type OfftakeSettings = {
  enabled: boolean;
  stages: OfftakeStageDef[];
  loss_reasons: Record<string, string>;
  doc_kinds: Record<string, string>;
  incoterms: string[];
};

export type OfftakeProduct = { id: number; name: string; is_active: boolean; order_index: number };

/** Настройка «Продажи и offtake»: включена ли воронка offtake и её справочные значения (стадии, причины, виды документов). */
export function useOfftakeSettings() {
  const { data, isPending } = useQuery({
    queryKey: ["offtake-settings"],
    queryFn: async () => (await api.get<OfftakeSettings>("/api/deals/offtake/settings")).data,
    staleTime: 60_000,
  });
  return { settings: data ?? null, enabled: !!data?.enabled, isPending };
}

/** Название раздела /deals: при включённом offtake он целиком становится «Offtake контракты». */
export function useDealsTitle() {
  const { enabled } = useOfftakeSettings();
  return enabled ? "Offtake контракты" : "Сделки";
}

export function useOfftakeProducts(enabled = true) {
  return useQuery({
    queryKey: ["offtake-products"],
    queryFn: async () => (await api.get<OfftakeProduct[]>("/api/deals/offtake/products")).data,
    staleTime: 60_000,
    enabled,
  });
}
