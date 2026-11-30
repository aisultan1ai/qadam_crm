/** Согласование документов и договоров по цепочке: типы API и общие запросы. */
import { useQuery, type QueryClient } from "@tanstack/react-query";

import { api } from "@/api/client";

export type ApprovalEntity = "document" | "contract";

export type ApprovalStep = {
  id: number;
  position: number;
  title: string;
  assignee_label: string;
  rule: "any" | "all";
  rule_label: string;
  status: "waiting" | "active" | "approved";
  due_at: string | null;
  overdue: boolean;
  approvers: { id: number; name: string; approved: boolean }[];
};

export type ApprovalDecision = {
  id: number;
  user_name: string;
  decision: "approve" | "return" | "reject" | "cancel";
  label: string;
  comment: string | null;
  step_title: string | null;
  created_at: string | null;
};

export type ApprovalRequest = {
  id: number;
  entity_type: ApprovalEntity;
  entity_id: number;
  entity_label: string;
  entity_url: string;
  route_name: string;
  status: "in_progress" | "approved" | "rejected" | "cancelled";
  status_label: string;
  author: { id: number; name: string } | null;
  comment: string | null;
  created_at: string | null;
  finished_at: string | null;
  version_changed: boolean;
  steps: ApprovalStep[];
  decisions: ApprovalDecision[];
  can_approve: boolean;
  can_return: boolean;
  can_reject: boolean;
  can_cancel: boolean;
};

export type RouteStep = {
  title: string;
  assignee_type: "user" | "role" | "department" | "manager";
  assignee_id: number | null;
  assignee_label: string;
  rule: "any" | "all";
  due_days: number | null;
};

export type ApprovalRoute = {
  id: number;
  name: string;
  applies_to: "any" | ApprovalEntity;
  is_active: boolean;
  steps: RouteStep[];
};

export type EntityApprovals = {
  requests: ApprovalRequest[];
  can_start: boolean;
  routes: ApprovalRoute[];
  can_manage_routes: boolean;
};

export type ApprovalBrief = {
  id: number;
  entity_type: ApprovalEntity;
  entity_type_label: string;
  entity_label: string;
  url: string;
  route_name: string;
  author_name: string;
  step_title: string | null;
  step_no: number | null;
  steps_total: number;
  activated_at: string | null;
  due_at: string | null;
  overdue: boolean;
  created_at: string | null;
  status?: ApprovalRequest["status"];
  status_label?: string;
  finished_at?: string | null;
};

export const STATUS_TONE: Record<ApprovalRequest["status"], string> = {
  in_progress: "bg-brand-50 text-brand-700 dark:bg-brand-500/15 dark:text-brand-300",
  approved: "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300",
  rejected: "bg-rose-50 text-rose-700 dark:bg-rose-500/15 dark:text-rose-300",
  cancelled: "bg-zinc-100 text-zinc-600 dark:bg-white/5 dark:text-zinc-300",
};

/** Сколько согласований ждут моего решения (бейдж в меню «Входящие»). */
export function useApprovalsCount(online = true) {
  const { data } = useQuery({
    queryKey: ["approvals", "inbox", "count"],
    queryFn: async () => (await api.get<{ count: number }>("/api/approvals/inbox/count")).data.count,
    refetchInterval: online ? 60_000 : false,
    staleTime: 30_000,
  });
  return data ?? 0;
}

/** После любого решения: карточка записи, списки «На согласовании», «Мой день», статусы документа/договора. */
export function invalidateApprovals(qc: QueryClient, entityType: ApprovalEntity, entityId: number) {
  qc.invalidateQueries({ queryKey: ["approvals"] });
  qc.invalidateQueries({ queryKey: ["my-day"] });
  qc.invalidateQueries({ queryKey: ["notifications"] });
  if (entityType === "document") {
    qc.invalidateQueries({ queryKey: ["doc-card", entityId] });
    qc.invalidateQueries({ queryKey: ["docs"] });
  } else {
    qc.invalidateQueries({ queryKey: ["contract", entityId] });
    qc.invalidateQueries({ queryKey: ["contracts"] });
  }
}
