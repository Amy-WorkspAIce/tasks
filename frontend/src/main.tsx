import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { takeIdentityFromUrl, takeKeyFromUrl } from "./api";
import { followSuiteTheme } from "@amy-workspaice/suite/theme";
import { FormPage } from "./views/Templates";
import "./brand/fonts/fonts.css";
import "./brand/tokens.css";
import "@amy-workspaice/suite/links.css";
import "./styles.css";
import "@amy-workspaice/suite/wouldappear.css";

followSuiteTheme("tasks");
takeKeyFromUrl();

if (location.pathname.startsWith("/f/")) {
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <FormPage path={location.pathname} />
    </StrictMode>,
  );
} else
void takeIdentityFromUrl().then((signInError) =>
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <App signInError={signInError} />
    </StrictMode>,
  ),
);
