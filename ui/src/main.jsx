import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import './index.css';
import App from './App.jsx';
import { LangProvider } from './i18n/LangContext.jsx';
import { redirectToCanonicalHost } from './canonicalHost.js';

if (import.meta.env.PROD) redirectToCanonicalHost();

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <LangProvider>
      <App />
    </LangProvider>
  </StrictMode>,
);
