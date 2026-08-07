"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import type {
  Capability,
  CommandInput,
  CommandName,
  CreateProjectRequest,
  NewProjectConfigResponse,
  RepoVisibility,
  ScaffoldedProject,
  StackTemplate,
} from "@/types/api";

interface NewProjectFormProps {
  config: NewProjectConfigResponse | null;
}

const STACK_OPTIONS: { value: StackTemplate; label: string; languages: string[]; frameworks: string[] }[] = [
  { value: "fastapi-nextjs", label: "FastAPI + Next.js", languages: ["python", "typescript"], frameworks: ["fastapi", "nextjs"] },
  { value: "fastapi-only", label: "Solo FastAPI", languages: ["python"], frameworks: ["fastapi"] },
  { value: "nextjs-only", label: "Solo Next.js", languages: ["typescript"], frameworks: ["nextjs"] },
];

const CAPABILITY_OPTIONS: { value: Capability; label: string; sublabel: string }[] = [
  { value: "create_workspace", label: "create_workspace", sublabel: "Genera el workspace vacío" },
  { value: "read", label: "read", sublabel: "Lee ficheros y estructura" },
  { value: "modify_code", label: "modify_code", sublabel: "Edita ficheros del proyecto" },
  { value: "run_tests", label: "run_tests", sublabel: "Ejecuta la suite de pruebas (exige el comando 'test')" },
  { value: "open_pull_request", label: "open_pull_request", sublabel: "Crea Pull Requests en el repositorio" },
];

const COMMAND_NAMES: CommandName[] = [
  "build",
  "compose_config",
  "lint",
  "prepare_backend",
  "prepare_frontend",
  "test",
  "typecheck",
];

const COMMAND_PLACEHOLDERS: Record<CommandName, string> = {
  test: "uv run pytest",
  lint: "uv run ruff check .",
  typecheck: "uv run mypy .",
  build: "npm run build",
  compose_config: "docker compose config",
  prepare_backend: "uv sync",
  prepare_frontend: "npm ci",
};

interface DraftCommand {
  name: CommandName;
  command: string;
  workdir: string;
}

export function NewProjectForm({ config }: NewProjectFormProps) {
  const [slug, setSlug] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [stack, setStack] = useState<StackTemplate>("fastapi-nextjs");
  const [pythonVersion, setPythonVersion] = useState(config?.default_python_version ?? "3.12");
  const [nodeVersion, setNodeVersion] = useState(config?.default_node_version ?? "22");
  const [repoVisibility, setRepoVisibility] = useState<RepoVisibility>("private");
  const [capabilities, setCapabilities] = useState<Set<Capability>>(
    new Set(["create_workspace", "read", "modify_code"]),
  );
  const [commands, setCommands] = useState<DraftCommand[]>([]);

  const remainingCommandNames = useMemo(
    () => COMMAND_NAMES.filter((n) => !commands.some((c) => c.name === n)),
    [commands],
  );
  const [addName, setAddName] = useState<CommandName>(remainingCommandNames[0] ?? "test");
  // El nombre efectivamente seleccionado: si `addName` quedó fuera de las
  // claves aún disponibles (por ejemplo tras quitar y volver a añadir un
  // comando), cae al primero disponible en vez de dejar el <select> desincronizado.
  const effectiveAddName = remainingCommandNames.includes(addName)
    ? addName
    : (remainingCommandNames[0] ?? addName);
  const [addCommand, setAddCommand] = useState("");
  const [addWorkdir, setAddWorkdir] = useState(".");

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<ScaffoldedProject | null>(null);

  const stackOption = STACK_OPTIONS.find((s) => s.value === stack) ?? STACK_OPTIONS[0];

  function toggleCapability(capability: Capability) {
    setCapabilities((prev) => {
      const next = new Set(prev);
      if (next.has(capability)) {
        next.delete(capability);
      } else {
        next.add(capability);
      }
      return next;
    });
  }

  function addCommandRow() {
    if (!addCommand.trim()) {
      return;
    }
    setCommands((prev) => [
      ...prev,
      { name: effectiveAddName, command: addCommand.trim(), workdir: addWorkdir.trim() || "." },
    ]);
    setAddCommand("");
    setAddWorkdir(".");
    const remaining = COMMAND_NAMES.filter(
      (n) => n !== effectiveAddName && !commands.some((c) => c.name === n),
    );
    setAddName(remaining[0] ?? effectiveAddName);
  }

  function removeCommandRow(name: CommandName) {
    setCommands((prev) => prev.filter((c) => c.name !== name));
  }

  const canSubmit = slug.trim().length >= 3 && name.trim().length > 0 && !submitting;

  async function handleSubmit() {
    setSubmitting(true);
    setError(null);
    try {
      const payload: CreateProjectRequest = {
        slug: slug.trim(),
        name: name.trim(),
        description: description.trim(),
        stack,
        python_version: pythonVersion,
        node_version: nodeVersion,
        repo_visibility: repoVisibility,
        capabilities: [...capabilities],
        commands: commands.map<CommandInput>((c) => ({
          name: c.name,
          command: c.command,
          workdir: c.workdir,
        })),
      };
      const response = await fetch("/api/projects/new", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const result = (await response.json()) as ScaffoldedProject | { error: string };
      if (!response.ok) {
        throw new Error("error" in result ? result.error : "No se ha podido crear el proyecto.");
      }
      setCreated(result as ScaffoldedProject);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Ha ocurrido un error.");
    } finally {
      setSubmitting(false);
    }
  }

  if (created) {
    return (
      <div className="sf-page npf-page">
        <div className="npf-breadcrumb">
          <Link href="/factory/projects">Proyectos</Link>
          <span className="npf-sep">›</span>
          <span className="npf-current">Nuevo proyecto</span>
        </div>
        <div className="npf-card">
          <div className="npf-card-header">
            <div className="npf-card-icon npf-card-icon--teal">✅</div>
            <div>
              <div className="npf-card-title">Proyecto creado</div>
              <div className="npf-card-desc">
                {created.status === "repository_created"
                  ? "Scaffold generado y repositorio remoto creado."
                  : "Scaffold generado. No se creó repositorio remoto."}
              </div>
            </div>
          </div>
          <div className="npf-card-body">
            <div className="npf-summary-row">
              <div className="npf-summary-key">Slug</div>
              <div className="npf-summary-val npf-summary-val--mono">{created.slug}</div>
            </div>
            <div className="npf-summary-row">
              <div className="npf-summary-key">Nombre</div>
              <div className="npf-summary-val">{created.name}</div>
            </div>
            {created.repository_url && (
              <div className="npf-summary-row">
                <div className="npf-summary-key">Repositorio</div>
                <div className="npf-summary-val npf-summary-val--mono">{created.repository_url}</div>
              </div>
            )}
            {created.warnings.length > 0 && (
              <div className="alert alert--error" role="alert">
                {created.warnings.join(" ")}
              </div>
            )}
            <div style={{ display: "flex", gap: 12 }}>
              <Link href="/factory/projects" className="npf-btn npf-btn-primary">
                Ver en Proyectos
              </Link>
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="sf-page npf-page">
      {/* Breadcrumb */}
      <div className="npf-breadcrumb">
        <Link href="/factory/projects">Proyectos</Link>
        <span className="npf-sep">›</span>
        <span className="npf-current">Nuevo proyecto</span>
      </div>

      {/* Cabecera */}
      <div style={{ marginBottom: 20 }}>
        <div className="npf-title-row">
          <h1 className="sf-page-title">Crear nuevo proyecto</h1>
          <span className="npf-chip-new">Nuevo</span>
        </div>
        <p className="sf-page-subtitle">
          Define los metadatos, las capacidades habilitadas y los comandos disponibles. El
          workspace se generará automáticamente.
        </p>
      </div>

      {/* Steps (informativo) */}
      <div className="npf-steps" style={{ marginBottom: 20 }}>
        <div className="npf-step npf-step--done">
          <div className="npf-step-circle">1</div>
          <div className="npf-step-label">Metadatos</div>
        </div>
        <div className="npf-step-connector npf-step-connector--done" />
        <div className="npf-step npf-step--active">
          <div className="npf-step-circle">2</div>
          <div className="npf-step-label">Capacidades y comandos</div>
        </div>
        <div className="npf-step-connector" />
        <div className="npf-step">
          <div className="npf-step-circle">3</div>
          <div className="npf-step-label">Revisar y crear</div>
        </div>
      </div>

      <div className="npf-content">
        <div className="npf-main">
          {/* Metadatos */}
          <div className="npf-card">
            <div className="npf-card-header">
              <div className="npf-card-icon npf-card-icon--navy">📋</div>
              <div>
                <div className="npf-card-title">Metadatos del proyecto</div>
                <div className="npf-card-desc">Identificador, descripción y stack tecnológico</div>
              </div>
            </div>
            <div className="npf-card-body">
              <div className="npf-field-row">
                <div className="npf-field">
                  <label htmlFor="npf-slug">
                    Slug / ID<span className="npf-req">*</span>
                  </label>
                  <input
                    id="npf-slug"
                    type="text"
                    value={slug}
                    onChange={(e) => setSlug(e.target.value.toLowerCase())}
                    placeholder="ej. mi-proyecto"
                  />
                  <span className="npf-field-hint">
                    Identificador único. Solo letras minúsculas, números y guiones.
                  </span>
                </div>
                <div className="npf-field">
                  <label htmlFor="npf-name">
                    Nombre mostrado<span className="npf-req">*</span>
                  </label>
                  <input
                    id="npf-name"
                    type="text"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="ej. Mi Proyecto"
                  />
                </div>
              </div>

              <div className="npf-field">
                <label htmlFor="npf-description">Descripción</label>
                <textarea
                  id="npf-description"
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="Breve descripción del propósito del proyecto…"
                />
              </div>

              <div className="npf-field">
                <label htmlFor="npf-stack">Stack</label>
                <select id="npf-stack" value={stack} onChange={(e) => setStack(e.target.value as StackTemplate)}>
                  {STACK_OPTIONS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
                <div className="npf-stack-badges">
                  {stackOption.languages.map((l) => (
                    <span key={l} className="npf-stack-badge">
                      {l}
                    </span>
                  ))}
                  {stackOption.frameworks.map((f) => (
                    <span key={f} className="npf-stack-badge">
                      {f}
                    </span>
                  ))}
                </div>
              </div>

              <div className="npf-field-row">
                {stackOption.value !== "nextjs-only" && (
                  <div className="npf-field">
                    <label htmlFor="npf-python">Versión Python</label>
                    <select id="npf-python" value={pythonVersion} onChange={(e) => setPythonVersion(e.target.value)}>
                      <option value="3.12">3.12</option>
                      <option value="3.11">3.11</option>
                      <option value="3.10">3.10</option>
                    </select>
                  </div>
                )}
                {stackOption.value !== "fastapi-only" && (
                  <div className="npf-field">
                    <label htmlFor="npf-node">Versión Node</label>
                    <select id="npf-node" value={nodeVersion} onChange={(e) => setNodeVersion(e.target.value)}>
                      <option value="22">22</option>
                      <option value="20">20</option>
                      <option value="18">18</option>
                    </select>
                  </div>
                )}
                <div className="npf-field">
                  <label htmlFor="npf-visibility">Repositorio</label>
                  <select
                    id="npf-visibility"
                    value={repoVisibility}
                    onChange={(e) => setRepoVisibility(e.target.value as RepoVisibility)}
                    disabled={!config?.repository_creation_available}
                  >
                    <option value="private">Privado</option>
                    <option value="public">Público</option>
                  </select>
                  {!config?.repository_creation_available && (
                    <span className="npf-field-hint">
                      No hay sesión configurada para crear repositorios remotos: solo se
                      generará el scaffold local.
                    </span>
                  )}
                </div>
              </div>
            </div>
          </div>

          {/* Capacidades */}
          <div className="npf-card">
            <div className="npf-card-header">
              <div className="npf-card-icon npf-card-icon--teal">⚡</div>
              <div>
                <div className="npf-card-title">Capacidades habilitadas</div>
                <div className="npf-card-desc">Qué puede hacer el agente sobre este proyecto</div>
              </div>
            </div>
            <div className="npf-card-body">
              <div className="npf-cap-grid">
                {CAPABILITY_OPTIONS.map((option) => {
                  const checked = capabilities.has(option.value);
                  return (
                    <button
                      type="button"
                      key={option.value}
                      className={checked ? "npf-cap-item npf-cap-item--checked" : "npf-cap-item"}
                      onClick={() => toggleCapability(option.value)}
                      aria-pressed={checked}
                    >
                      <span className="npf-cap-check">{checked ? "✓" : ""}</span>
                      <span>
                        <div className="npf-cap-label">{option.label}</div>
                        <div className="npf-cap-sublabel">{option.sublabel}</div>
                      </span>
                    </button>
                  );
                })}
              </div>
              <div className="npf-field-hint">
                Puedes cambiar las capacidades habilitadas más adelante incorporando el proyecto
                al catálogo (config/projects.yaml).
              </div>
            </div>
          </div>

          {/* Comandos */}
          <div className="npf-card npf-card--active">
            <div className="npf-card-header" style={{ background: "#f6f4ef" }}>
              <div className="npf-card-icon npf-card-icon--navy">⌨️</div>
              <div>
                <div className="npf-card-title">Comandos disponibles</div>
                <div className="npf-card-desc">Mapeo clave → línea de shell para build, test, lint…</div>
              </div>
            </div>
            <div className="npf-card-body">
              {commands.length > 0 ? (
                <table className="npf-cmd-table">
                  <thead>
                    <tr>
                      <th style={{ width: "22%" }}>Clave</th>
                      <th>Comando shell</th>
                      <th style={{ width: "18%" }}>Workdir</th>
                      <th style={{ width: 40 }} />
                    </tr>
                  </thead>
                  <tbody>
                    {commands.map((command) => (
                      <tr key={command.name}>
                        <td>
                          <span className="npf-cmd-key">{command.name}</span>
                        </td>
                        <td>
                          <span className="npf-cmd-val">{command.command}</span>
                        </td>
                        <td>
                          <span className="npf-cmd-val">{command.workdir}</span>
                        </td>
                        <td>
                          <button
                            type="button"
                            className="npf-cmd-remove"
                            onClick={() => removeCommandRow(command.name)}
                            aria-label={`Quitar comando ${command.name}`}
                          >
                            ⊗
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <div className="npf-cmd-empty">Sin comandos declarados todavía.</div>
              )}

              {remainingCommandNames.length > 0 && (
                <div className="npf-cmd-add-row">
                  <select
                    value={effectiveAddName}
                    onChange={(e) => setAddName(e.target.value as CommandName)}
                  >
                    {remainingCommandNames.map((n) => (
                      <option key={n} value={n}>
                        {n}
                      </option>
                    ))}
                  </select>
                  <input
                    className="npf-cmd-input-command"
                    type="text"
                    value={addCommand}
                    onChange={(e) => setAddCommand(e.target.value)}
                    placeholder={COMMAND_PLACEHOLDERS[effectiveAddName]}
                  />
                  <input
                    className="npf-cmd-input-workdir"
                    type="text"
                    value={addWorkdir}
                    onChange={(e) => setAddWorkdir(e.target.value)}
                    placeholder="workdir"
                  />
                  <button
                    type="button"
                    className="npf-btn-add-cmd"
                    onClick={addCommandRow}
                    disabled={!addCommand.trim()}
                  >
                    + Añadir
                  </button>
                </div>
              )}
            </div>
          </div>

          {/* Referencia de endpoints */}
          <div className="npf-card npf-card--dark">
            <div className="npf-card-header">
              <div style={{ fontSize: 18 }}>🔌</div>
              <div>
                <div className="npf-card-title">Endpoints FastAPI</div>
                <div className="npf-card-desc">El backend expone estos endpoints para esta pantalla</div>
              </div>
            </div>
            <div className="npf-card-body">
              <div className="npf-endpoint-card">
                <div className="npf-endpoint-title">Crear proyecto</div>
                <div className="npf-endpoint-line">
                  <span className="npf-ep-method">POST</span> /api/v1/projects/new
                </div>
                <div className="npf-endpoint-line npf-ep-grey" style={{ fontSize: 11 }}>
                  Body: slug, name, description, stack, capabilities, commands…
                </div>
                <div className="npf-endpoint-line npf-ep-grey" style={{ fontSize: 11 }}>
                  Response 200: ScaffoldedProjectResponse
                </div>
              </div>
              <div className="npf-endpoint-card">
                <div className="npf-endpoint-title">Listar proyectos creados</div>
                <div className="npf-endpoint-line">
                  <span className="npf-ep-method">GET</span> /api/v1/projects/new
                </div>
                <div className="npf-endpoint-line npf-ep-grey" style={{ fontSize: 11 }}>
                  Response 200: ProjectCreationListResponse
                </div>
              </div>
            </div>
          </div>
        </div>

        {/* Resumen */}
        <aside className="npf-aside">
          <div className="npf-card npf-summary">
            <div className="npf-summary-header">
              <span className="npf-summary-dot" />
              <div>
                <div className="npf-summary-header-title">Resumen del proyecto</div>
                <div className="npf-summary-header-sub">Vista previa antes de crear</div>
              </div>
            </div>
            <div className="npf-summary-body">
              <div className="npf-summary-row">
                <div className="npf-summary-key">Slug</div>
                <div className="npf-summary-val npf-summary-val--mono">
                  {slug || <span className="npf-summary-val--muted">(sin definir)</span>}
                </div>
              </div>
              <div className="npf-summary-row">
                <div className="npf-summary-key">Nombre</div>
                <div className="npf-summary-val">
                  {name || <span className="npf-summary-val--muted">(sin definir)</span>}
                </div>
              </div>
              <hr className="npf-summary-divider" />
              <div className="npf-summary-row">
                <div className="npf-summary-key">Stack</div>
                <div className="npf-stack-badges" style={{ marginTop: 4 }}>
                  {stackOption.languages.map((l) => (
                    <span key={l} className="npf-stack-badge">
                      {l}
                    </span>
                  ))}
                  {stackOption.frameworks.map((f) => (
                    <span key={f} className="npf-stack-badge">
                      {f}
                    </span>
                  ))}
                </div>
              </div>
              <hr className="npf-summary-divider" />
              <div className="npf-summary-row">
                <div className="npf-summary-key">Capacidades ({capabilities.size} de {CAPABILITY_OPTIONS.length})</div>
                <div className="npf-summary-caps">
                  {[...capabilities].map((cap) => (
                    <span key={cap} className="npf-summary-cap-badge">
                      {cap}
                    </span>
                  ))}
                </div>
              </div>
              <hr className="npf-summary-divider" />
              <div className="npf-summary-row">
                <div className="npf-summary-key">Comandos ({commands.length})</div>
                <div style={{ display: "flex", flexDirection: "column", gap: 3, marginTop: 4 }}>
                  {commands.map((c) => (
                    <span key={c.name} className="npf-cmd-key" style={{ fontSize: 11 }}>
                      {c.name}
                    </span>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </aside>
      </div>

      {error && (
        <div className="alert alert--error" role="alert" style={{ marginTop: 16 }}>
          {error}
        </div>
      )}

      {/* Footer */}
      <div className="npf-footer" style={{ marginTop: 20 }}>
        <Link href="/factory/projects" className="npf-btn npf-btn-ghost">
          Cancelar
        </Link>
        <button type="button" className="npf-btn npf-btn-primary" onClick={handleSubmit} disabled={!canSubmit}>
          {submitting ? "Creando…" : "Crear proyecto"}
        </button>
      </div>
    </div>
  );
}
