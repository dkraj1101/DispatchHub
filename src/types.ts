export interface Customer {
  id: string;
  name: string;
}

export interface AuthProfile {
  id: number;
  email: string;
  role: 'dispatcher' | 'driver';
  driver_id: number | null;
  name: string;
  phone: string;
  age: number | null;
}

export interface Citation {
  id: number;
  title: string;
  version: number;
  page: number;
  excerpt: string;
}

export interface ChatResult {
  answer: string;
  sources: Citation[];
  metrics: {
    elapsed_ms: number;
    embedding_tokens: number | null;
  };
}

export interface DocumentRecord {
  id: number;
  customer: string;
  title: string;
  version: number;
  passages: number;
  active: boolean | number;
}

export interface CaseSummary {
  id: number;
  status: string;
  extracted: {
    load_id: string | null;
  };
}

export interface CaseRecord extends CaseSummary {
  message: string;
  extraction_mode: string;
  extracted: {
    load_id: string | null;
    delay_minutes: number | null;
    reported_eta: string | null;
    delay_reason: string | null;
  };
  load: {
    appointment: string;
    customer: string;
  } | null;
  threshold_minutes: number | null;
  missing: string[];
  sources: Citation[];
  draft: string;
  approved_draft?: string;
  audit: Array<{
    event: string;
    actor: string;
    recorded_at: string;
  }>;
}

export interface Driver {
  id: number;
  name: string;
  phone: string;
  email: string;
  age: number | null;
  active: boolean;
  sms_opt_in: boolean;
}

export interface DriverInspection {
  driver: Pick<Driver, 'id' | 'name' | 'email' | 'phone' | 'age' | 'active' | 'sms_opt_in'>;
  routes: DeliveryRoute[];
  availability: AvailabilityRow[];
  waves: DriverWave[];
  messages: Array<{
    id: string;
    question: string;
    answer: string | null;
    status: string;
    created_at: string;
    route_name: string;
  }>;
}

export interface RouteStop {
  address: string;
  package: string;
}

export interface DeliveryRoute {
  id: number;
  name: string;
  service_date: string;
  stops: RouteStop[];
  status: 'planned' | 'assigned' | 'in_progress' | 'completed';
  driver_id: number | null;
  driver_name?: string | null;
  next_stop: number;
}

export interface SupportMessage {
  id: string;
  driver_name: string;
  route_name: string;
  question: string;
  answer: string | null;
  status: string;
  sources?: Array<{
    document: string;
    page: number;
    passage: string;
  }>;
}

export interface Wave {
  id: number;
  service_date: string;
  zone: string;
  starts_at: string;
  ends_at: string;
  capacity: number;
  assigned: number;
}

export interface AvailabilityRow {
  id: number;
  driver_id: number;
  name: string;
  service_date: string;
  status: 'requested' | 'available' | 'unavailable';
  starts_at: string | null;
  ends_at: string | null;
  responded_at: string | null;
}

export interface WaveAssignment {
  route_id: number;
  driver_id: number;
  wave_id: number;
}

export interface SmsRecord {
  id: number;
  name: string;
  purpose: string;
  status: string;
  error_code: string | null;
}

export interface SchedulingData {
  availability: AvailabilityRow[];
  waves: Wave[];
  assignments: WaveAssignment[];
  sms: SmsRecord[];
}

export interface DriverAvailabilityRequest {
  id: number;
  service_date: string;
  status: 'requested' | 'available' | 'unavailable';
  starts_at: string | null;
  ends_at: string | null;
  responded_at: string | null;
}

export interface DriverWave extends Wave {
  route_name: string;
}

export interface DriverScheduleData {
  requests: DriverAvailabilityRequest[];
  waves: DriverWave[];
}

export interface DriverChatMessage {
  id: string;
  question: string;
  answer: string | null;
  sources: Array<{
    document: string;
    page: number;
    passage: string;
  }>;
}

