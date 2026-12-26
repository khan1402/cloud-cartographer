{{/*
_helpers.tpl - small templates shared by the other files of the sample-app chart.
Rendered by Helm together with the chart; not used on its own.
*/}}

{{/* Labels on every object. Call: include "sample-app.labels" (dict "root" $ "component" "backend") */}}
{{- define "sample-app.labels" -}}
helm.sh/chart: {{ .root.Chart.Name }}-{{ .root.Chart.Version }}
app.kubernetes.io/managed-by: {{ .root.Release.Service }}
app.kubernetes.io/part-of: cloud-cartographer
{{ include "sample-app.selectorLabels" . }}
{{- end }}

{{/* Labels a Service or Deployment uses to find its pods. Must never change. */}}
{{- define "sample-app.selectorLabels" -}}
app.kubernetes.io/name: {{ .component }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
{{- end }}

{{/*
Full image name: repository:tag
The tag is required and has no default: before the first pipeline has pushed
an image, rendering fails, so ArgoCD shows an error instead of deploying an
image that does not exist. The tag must be a string: unquoted, a short SHA
such as 12345678 or 1234e567 would be read by YAML as a number.
*/}}
{{- define "sample-app.image" -}}
{{- $image := (index .root.Values .component).image -}}
{{- if not (kindIs "string" $image.tag) }}
{{- fail (printf "%s.image.tag must be a quoted string, got %s (image-tags.yaml)" .component (kindOf $image.tag)) }}
{{- end -}}
{{ $image.repository }}:{{ required (printf "%s.image.tag is empty: image-tags.yaml is written by the pipeline (job update-image-tags)" .component) $image.tag }}
{{- end }}

{{/* PostgreSQL image: used by the database and by the backend's init container */}}
{{- define "sample-app.postgresImage" -}}
{{ required "postgres.image.repository is required" .Values.postgres.image.repository }}:{{ required "postgres.image.tag is required" .Values.postgres.image.tag }}
{{- end }}

{{/*
config.js for the frontend. An empty API URL makes the browser call /api on
the same host, and the Ingress sends /api to the backend.
One definition, used twice: in the ConfigMap and in the checksum annotation
of the frontend pods, so a change here restarts the pods.
*/}}
{{- define "sample-app.frontendConfigJs" -}}
window.REACT_APP_API_URL = ""
{{- end }}
