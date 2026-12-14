import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { takeIdentityFromUrl, takeKeyFromUrl } from "./api";
import { followSuiteTheme } from "./suite/theme";
import { FormPage } from "./views/Templates";
// Brand foundation, vendored from github.com/Amy-WorkspAIce/brand: fonts, then tokens.
import "./brand/fonts/fonts.css";
import "./brand/tokens.css";
import "./styles.css";

// Follow the theme set in the hub (when opened from one); before the sign-in clears the URL.
followSuiteTheme("tasks");
takeKeyFromUrl();

// Intake forms (/f/<token>) are for people who may have no account: no sign-in needed.
if (location.pathname.startsWith("/f/")) {
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <FormPage path={location.pathname} />
    </StrictMode>,
  );
} else
// Signing in with a hub account (Open in the hub) happens before the app starts.
void takeIdentityFromUrl().then((signInError) =>
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <App signInError={signInError} />
    </StrictMode>,
  ),
);
