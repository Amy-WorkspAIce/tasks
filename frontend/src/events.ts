import { eventStream, fingerprint, sharedStream, type SharedStream } from "@amy-workspaice/suite/live";
import { getApiKey, type Api, type ChangeEvent } from "./api";

const streams = new WeakMap<Api, SharedStream<ChangeEvent>>();

/**
 * Follow change events. Every tab of this browser shares one stream (AMY-213): one tab holds the
 * connection and passes events to the others, so many open tabs don't use up the browser's six
 * connections to the server. Reconnects after a drop. Returns a function that stops following.
 */
export function follow(api: Api, onEvent: (e: ChangeEvent) => void): () => void {
  let stream = streams.get(api);
  if (!stream) {
    stream = sharedStream<ChangeEvent>(`tasks:${fingerprint(getApiKey())}`, eventStream((signal) => api.raw("/api/events", { signal })));
    streams.set(api, stream);
  }
  return stream.subscribe(onEvent);
}
