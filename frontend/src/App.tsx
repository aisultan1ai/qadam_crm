import { lazy, Suspense, useEffect } from "react";
import { Routes, Route, Navigate, useLocation } from "react-router-dom";
import { useAuth } from "@/store/auth";
import { trackPageview } from "@/lib/analytics";
import Layout from "@/components/Layout";
import Login from "@/pages/Login";
import Register from "@/pages/Register";
import Invite from "@/pages/Invite";
import Handoff from "@/pages/Handoff";
import VerifyEmail from "@/pages/VerifyEmail";
import ForgotPassword from "@/pages/ForgotPassword";
import ResetPassword from "@/pages/ResetPassword";
import ConfirmEmailChange from "@/pages/ConfirmEmailChange";
import { Loader } from "@/components/ui";
import { SkeletonWeekGrid } from "@/components/Skeleton";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import NoCompany from "@/components/NoCompany";
import { usePublicPageMeta } from "@/lib/pageTitle";

const Landing = lazy(() => import("@/pages/Landing"));
const Privacy = lazy(() => import("@/pages/Privacy"));
const Terms = lazy(() => import("@/pages/Terms"));
const Dashboard = lazy(() => import("@/pages/Dashboard"));
const Projects = lazy(() => import("@/pages/Projects"));
const ProjectDetail = lazy(() => import("@/pages/ProjectDetail"));
const Tasks = lazy(() => import("@/pages/Tasks"));
const TaskDetail = lazy(() => import("@/pages/TaskDetail"));
const Analytics = lazy(() => import("@/pages/Analytics"));
const Users = lazy(() => import("@/pages/Users"));
const Settings = lazy(() => import("@/pages/Settings"));
const Profile = lazy(() => import("@/pages/Profile"));
const Admin = lazy(() => import("@/pages/Admin"));
const Leads = lazy(() => import("@/pages/Leads"));
const Messenger = lazy(() => import("@/pages/Messenger"));
const PublicForm = lazy(() => import("@/pages/PublicForm"));
const Automations = lazy(() => import("@/pages/Automations"));
const AutomationEditor = lazy(() => import("@/pages/AutomationEditor"));
const Inbox = lazy(() => import("@/pages/Inbox"));
const Mail = lazy(() => import("@/pages/Mail"));
const Wiki = lazy(() => import("@/pages/Wiki"));
// Чанк календаря тяжёлый (react-big-calendar) — подгружаем заранее, чтобы сетка открывалась сразу.
const loadCalendarPage = () => import("@/pages/Calendar");
const CalendarPage = lazy(loadCalendarPage);
const BookingPublic = lazy(() => import("@/pages/BookingPublic"));
const TimeTracking = lazy(() => import("@/pages/TimeTracking"));
const People = lazy(() => import("@/pages/People"));
const OrgChart = lazy(() => import("@/pages/OrgChart"));
const Help = lazy(() => import("@/pages/Help"));
const Planner = lazy(() => import("@/pages/Planner"));
const Contacts = lazy(() => import("@/pages/Contacts"));
const CompanyCard = lazy(() => import("@/pages/CompanyCard"));
const Contracts = lazy(() => import("@/pages/Contracts"));
const ContractCard = lazy(() => import("@/pages/ContractCard"));
const ProfileSettings = lazy(() => import("@/pages/ProfileSettings"));
const Activity = lazy(() => import("@/pages/Activity"));
const Notifications = lazy(() => import("@/pages/Notifications"));
const AllIncoming = lazy(() => import("@/pages/AllIncoming"));
const Approvals = lazy(() => import("@/pages/Approvals"));
const TimeOff = lazy(() => import("@/pages/TimeOff"));
const DocumentPage = lazy(() => import("@/pages/DocumentPage"));
const DocumentGroups = lazy(() => import("@/pages/DocumentGroups"));
const Deals = lazy(() => import("@/pages/Deals"));
const DealPage = lazy(() => import("@/pages/deals/DealPage"));
const Reports = lazy(() => import("@/pages/Reports"));
const ProjectGantt = lazy(() => import("@/pages/ProjectGantt"));
const Whiteboard = lazy(() => import("@/pages/Whiteboard"));
const Calls = lazy(() => import("@/pages/Calls"));
const ObjectsPage = lazy(() => import("@/pages/Objects"));
const Documents = lazy(() => import("@/pages/Documents"));
const NotFound = lazy(() => import("@/pages/NotFound"));

function HomeGate() {
  const { me, ready } = useAuth();
  const { pathname } = useLocation();
  if (!ready) return <Loader />;
  if (!me) {
    if (pathname === "/") {
      return (
        <Suspense fallback={<Loader />}>
          <Landing />
        </Suspense>
      );
    }
    return <Navigate to={`/login?next=${encodeURIComponent(pathname)}`} replace />;
  }
  // Без компании рабочие страницы недоступны (сервер отвечает 401) — объясняем, а не уходим в цикл перезагрузок.
  if (!me.current_tenant && !(me.is_platform_admin && pathname.startsWith("/admin"))) {
    return <NoCompany />;
  }
  return <Layout />;
}

export default function App() {
  const { fetchMe, ready, me } = useAuth();
  const location = useLocation();
  usePublicPageMeta();
  useEffect(() => {
    fetchMe();
  }, []);

  useEffect(() => {
    if (!me) return;
    const t = window.setTimeout(() => {
      void loadCalendarPage().catch(() => undefined);
    }, 2500);
    return () => window.clearTimeout(t);
  }, [!!me]);

  useEffect(() => {
    trackPageview(location.pathname + location.search, document.title);
  }, [location.pathname, location.search]);

  if (!ready) return <Loader />;

  return (
    <ErrorBoundary>
    <Routes>
      <Route
        path="/login"
        element={
          <Suspense fallback={<Loader />}>
            <Login />
          </Suspense>
        }
      />
      <Route
        path="/register"
        element={
          <Suspense fallback={<Loader />}>
            <Register />
          </Suspense>
        }
      />
      <Route path="/auth/handoff" element={<Handoff />} />
      <Route
        path="/invite/:token"
        element={
          <Suspense fallback={<Loader />}>
            <Invite />
          </Suspense>
        }
      />
      <Route path="/verify-email" element={<VerifyEmail />} />
      <Route path="/forgot-password" element={<ForgotPassword />} />
      <Route path="/reset-password" element={<ResetPassword />} />
      <Route path="/confirm-email-change" element={<ConfirmEmailChange />} />
      <Route
        path="/f/:slug/:formId"
        element={
          <Suspense fallback={<Loader />}>
            <PublicForm />
          </Suspense>
        }
      />
      <Route
        path="/book/:tenantSlug/:pageSlug"
        element={
          <Suspense fallback={<Loader />}>
            <BookingPublic />
          </Suspense>
        }
      />
      <Route
        path="/privacy"
        element={
          <Suspense fallback={<Loader />}>
            <Privacy />
          </Suspense>
        }
      />
      <Route
        path="/terms"
        element={
          <Suspense fallback={<Loader />}>
            <Terms />
          </Suspense>
        }
      />
      <Route path="/" element={<HomeGate />}>
        <Route index element={<Dashboard />} />
        <Route path="projects" element={<Projects />} />
        <Route path="projects/:id" element={<ProjectDetail />} />
        <Route path="tasks" element={<Tasks />} />
        <Route path="tasks/:id" element={<TaskDetail />} />
        <Route path="analytics" element={<Analytics />} />
        <Route path="users/*" element={<Users />} />
        <Route path="settings/*" element={<Settings />} />
        <Route path="profile" element={<Profile />} />
        <Route path="profile/settings" element={<ProfileSettings />} />
        <Route path="admin" element={<Admin />} />
        <Route path="leads" element={<Leads />} />
        <Route path="messenger" element={<Messenger />} />
        <Route path="messenger/:channelId" element={<Messenger />} />
        <Route path="automations" element={<Automations />} />
        <Route path="automations/new" element={<AutomationEditor />} />
        <Route path="automations/:id" element={<AutomationEditor />} />
        <Route path="inbox" element={<Inbox />} />
        <Route path="mail" element={<Mail />} />
        <Route path="wiki" element={<Wiki />} />
        <Route path="wiki/:slug" element={<Wiki />} />
        <Route
          path="calendar"
          element={
            <Suspense fallback={<SkeletonWeekGrid />}>
              <CalendarPage />
            </Suspense>
          }
        />
        <Route path="time" element={<TimeTracking />} />
        <Route path="people" element={<People />} />
        <Route path="people/:id" element={<Profile />} />
        <Route path="org-chart" element={<OrgChart />} />
        <Route path="help" element={<Help />} />
        <Route path="planner" element={<Planner />} />
        <Route path="contacts" element={<Contacts />} />
        <Route path="contacts/companies/:id" element={<CompanyCard />} />
        <Route path="contracts" element={<Contracts />} />
        <Route path="contracts/:id" element={<ContractCard />} />
        <Route path="activity" element={<Activity />} />
        <Route path="notifications" element={<Notifications />} />
        <Route path="incoming" element={<AllIncoming />} />
        <Route path="approvals" element={<Approvals />} />
        <Route path="timeoff" element={<TimeOff />} />
        <Route path="deals" element={<Deals />} />
        <Route path="deals/:id" element={<DealPage />} />
        <Route path="reports" element={<Reports />} />
        <Route path="projects/:id/gantt" element={<ProjectGantt />} />
        <Route path="whiteboard" element={<Whiteboard />} />
        <Route path="calls" element={<Calls />} />
        <Route path="objects" element={<ObjectsPage />} />
        <Route path="documents" element={<Documents />} />
        <Route path="documents/:id" element={<DocumentPage />} />
        <Route path="documents/by/:scope" element={<DocumentGroups />} />
        <Route path="documents/by/:scope/:id" element={<DocumentGroups />} />
        <Route path="directories" element={<Navigate to="/settings/directories" replace />} />
        <Route path="integrations" element={<Navigate to="/settings/services" replace />} />
        {/* 404 внутри Layout — авторизованный юзер видит sidebar/header */}
        <Route path="*" element={<NotFound />} />
      </Route>
      {/* Публичный 404 — для неавторизованных ошибок URL */}
      <Route
        path="*"
        element={
          <Suspense fallback={<Loader />}>
            <NotFound />
          </Suspense>
        }
      />
    </Routes>
    </ErrorBoundary>
  );
}
