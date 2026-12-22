import { QueryClient, QueryClientProvider, useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useContext, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, Link, Navigate, NavLink, Route, RouterProvider, Routes, useLocation, useParams } from "react-router-dom";
import { api, type User } from "./api";
import "./index.css";
import Collections from "./pages/Collections";
import Discover from "./pages/Discover";
import Import from "./pages/Import";
import Library from "./pages/Library";
import Packs from "./pages/Packs";
import { Blocked, History, Queue } from "./pages/Activity";
import Requests from "./pages/Requests";
import Series from "./pages/Series";
import Settings from "./pages/Settings";
import Wanted, { Upgrades } from "./pages/Wanted";
import { Button, Count, ErrorNote, Loading } from "./ui";

const UserContext = createContext<User>(null as unknown as User);
export const useUser = () => useContext(UserContext);

function SignIn({ setup }: { setup: boolean }) {
  const client = useQueryClient();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<unknown>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    try {
      await api(setup ? "/auth/setup" : "/auth/login", { body: { username, password } });
      await client.invalidateQueries();
    } catch (e) {
      setError(e);
    }
  }

  return (
    <form onSubmit={submit} className="mx-auto mt-32 flex w-72 flex-col gap-3">
      <div className="flex items-center gap-3">
        <img src="/logo.svg" alt="" className="h-10 w-10" />
        <h1>CorgArr</h1>
      </div>
      <p className="text-sm text-muted">{setup ? "Create the admin account." : "Sign in to continue."}</p>
      <input placeholder="Username" aria-label="Username" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} autoFocus />
      <input placeholder="Password" aria-label="Password" type="password" autoComplete={setup ? "new-password" : "current-password"} value={password} onChange={(e) => setPassword(e.target.value)} />
      <Button tone="primary" disabled={!username || !password}>{setup ? "Create account" : "Sign in"}</Button>
      <ErrorNote error={error} />
    </form>
  );
}

type Notice = { level: "error" | "warning"; text: string; link: string; action: string };
type Summary = { notices: Notice[]; requests: number; failed: number };

/** What needs an admin's attention, on top of every page. */
function Notices({ notices }: { notices: Notice[] }) {
  if (!notices.length) return null;
  return (
    <ul aria-label="Needs attention" className="mb-5 divide-y divide-line rounded border border-line bg-dark text-sm">
      {notices.map((n) => (
        <li key={n.text} className={`flex flex-wrap items-center gap-x-3 gap-y-1 border-l-[3px] px-3 py-2 ${n.level === "error" ? "border-l-error" : "border-l-warning"}`}>
          <span className="min-w-0 flex-1 basis-64 break-words">{n.text}</span>
          <Link className="text-primary hover:underline" to={n.link}>{n.action}</Link>
        </li>
      ))}
    </ul>
  );
}

/** A page per series: windows and messages of one do not carry over to the next. */
function SeriesPage() {
  return <Series key={useParams().id} />;
}

function Shell({ user }: { user: User }) {
  const client = useQueryClient();
  const admin = user.role === "admin";
  const wide = useLocation().pathname === "/";  // Discover's rows of posters use the whole screen
  const summary = useQuery({ queryKey: ["notices"], queryFn: () => api<Summary>("/notices"), enabled: admin, refetchInterval: 20000 });
  // A full reload drops every cached answer of the old session and shows the sign-in page.
  const signOut = async () => { await api("/auth/logout", { method: "POST" }); client.clear(); window.location.assign("/"); };
  // Everyone lands on Discover and can follow their requests; the rest is for admins.
  const links: [string, string, number?][] = [
    ["/", "Discover"], ["/requests", "Requests", summary.data?.requests], ["/collections", "Collections"],
    ...(admin ? [["/library", "Library"], ["/wanted", "Wanted"], ["/activity", "Activity", summary.data?.failed], ["/settings", "Settings"]] as [string, string, number?][] : []),
  ];
  return (
    <UserContext.Provider value={user}>
      <div className="flex min-h-screen flex-col md:flex-row">
        <aside className="flex shrink-0 flex-col border-line bg-dark max-md:border-b md:sticky md:top-0 md:h-screen md:w-60 md:border-r">
          <div className="flex items-center gap-3 px-5 py-4 max-md:py-2">
            <img src="/logo.svg" alt="" className="h-8 w-8" />
            <span className="flex-1 text-lg font-bold tracking-wide">CorgArr</span>
            <Button className="md:hidden" onClick={signOut}>Sign out</Button>
          </div>
          <nav aria-label="Main" className="flex max-md:flex-wrap max-md:px-3 md:flex-col">
            {links.map(([to, label, count]) => (
              <NavLink key={to} to={to} end={to === "/"}
                className={({ isActive }) => `border-brand px-5 py-3 text-[0.95rem] max-md:border-b-2 max-md:px-2.5 max-md:py-2 max-md:text-sm md:border-l-[3px] ${
                  isActive ? "bg-hover text-brand" : "border-transparent text-muted hover:bg-hover hover:text-ink"}`}>
                {label}{!!count && <Count n={count} />}
              </NavLink>
            ))}
          </nav>
          <div className="mt-auto flex items-center gap-2 border-line px-5 py-3 max-md:hidden md:border-t">
            <span className="min-w-0 flex-1 truncate text-sm text-muted">{user.username}</span>
            <Button onClick={signOut}>Sign out</Button>
          </div>
        </aside>
        <main className="min-w-0 flex-1 px-6 py-6 max-md:px-4">
          <div className={`mx-auto ${wide ? "max-w-[120rem]" : "max-w-6xl"}`}>
            {admin && <Notices notices={summary.data?.notices ?? []} />}
            <Routes>
              <Route path="/" element={<Discover />} />
              <Route path="/series/:id" element={<SeriesPage />} />
              <Route path="/requests" element={<Requests />} />
              <Route path="/collections" element={<Collections />} />
              {admin && (
                <>
                  <Route path="/library" element={<Library />} />
                  <Route path="/library/import" element={<Import />} />
                  <Route path="/wanted" element={<Wanted />} />
                  <Route path="/wanted/upgrades" element={<Upgrades />} />
                  <Route path="/activity" element={<Queue />} />
                  <Route path="/activity/history" element={<History />} />
                  <Route path="/activity/blocked" element={<Blocked />} />
                  <Route path="/activity/packs" element={<Packs />} />
                  <Route path="/settings" element={<Settings />} />
                  {/* Addresses from before the menu was regrouped. */}
                  <Route path="/import" element={<Navigate to="/library/import" replace />} />
                  <Route path="/queue" element={<Navigate to="/activity" replace />} />
                  <Route path="/packs" element={<Navigate to="/activity/packs" replace />} />
                </>
              )}
              <Route path="*" element={<p className="text-muted">There is no such page. <Link className="text-primary hover:underline" to="/">Go to Discover</Link></p>} />
            </Routes>
          </div>
        </main>
      </div>
    </UserContext.Provider>
  );
}

function App() {
  const status = useQuery({ queryKey: ["auth-status"], queryFn: () => api<{ needs_setup: boolean }>("/auth/status") });
  const me = useQuery({ queryKey: ["me"], queryFn: () => api<User>("/auth/me"), retry: false });
  if (status.isLoading || me.isLoading) return <div className="p-8"><Loading /></div>;
  if (status.error) return <div className="p-8"><ErrorNote error={status.error} /></div>;
  if (!me.data) return <SignIn setup={!!status.data?.needs_setup} />;
  return <Shell user={me.data} />;
}

const client = new QueryClient({ defaultOptions: { queries: { refetchOnWindowFocus: false, staleTime: 5_000 } } });

const router = createBrowserRouter([{ path: "*", element: <App /> }]);

createRoot(document.getElementById("root")!).render(
  <QueryClientProvider client={client}>
    <RouterProvider router={router} />
  </QueryClientProvider>,
);
