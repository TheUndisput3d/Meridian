export type Person = { name?: string; email: string };

export type MessageSummary = {
  id: string;
  thread_id: string;
  sender: Person;
  to?: Person[];
  cc?: Person[];
  subject?: string;
  snippet?: string;
  date: string;
  labels?: string[];
  unread?: boolean;
};

export type Message = MessageSummary & { body?: string };

export type ThreadView = { id: string; subject: string; messages: Message[] };

export type InboxResult = { messages: MessageSummary[]; note?: string };

export type Attendee = {
  email: string;
  name?: string;
  response?: "needsAction" | "accepted" | "declined" | "tentative";
  optional?: boolean;
  organizer?: boolean;
  is_self?: boolean;
};

export type CalendarEvent = {
  id: string;
  title: string;
  start: string;
  end: string;
  all_day?: boolean;
  location?: string;
  description?: string;
  attendees?: Attendee[];
  meet_link?: string | null;
  html_link?: string;
  status?: string;
};

export type EventsResult = { timezone: string; events: CalendarEvent[] };

export type Task = {
  id: string;
  list_id: string;
  title: string;
  notes?: string;
  due?: string | null;
  status?: "open" | "done";
};

export type TasksResult = { tasks: Task[] };

export type GoogleStatus = {
  mode: "demo" | "real";
  configured: boolean;
  connected: boolean;
  needs_reconnect: boolean;
  email?: string | null;
  scopes: string[];
  missing_scopes: string[];
  connected_at?: string | null;
  last_error?: string | null;
  redirect_uri: string;
};
