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

{{/* Full image name: repository:tag */}}
{{- define "sample-app.image" -}}
{{- $image := (index .root.Values .component).image -}}
{{ $image.repository }}:{{ $image.tag | default .root.Chart.AppVersion }}
{{- end }}