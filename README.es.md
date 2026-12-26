# multisim-mcp

**Permite que un asistente de IA abra, entienda y simule tus circuitos de NI Multisim.**

Servidor [MCP](https://modelcontextprotocol.io) para NI Multisim 14.x en Windows. Le preguntas a Claude «¿qué hace este
circuito?» o «¿cuál es su frecuencia de corte?» y él abre el archivo, lee las conexiones, lanza la simulación en
Multisim y responde con los valores medidos.

[English version](README.md)

![Multiplicador 4x4 en Multisim: 3 x 5 = 0F](docs/images/multiplier_running.png)

## Qué puede hacer

- Buscar, abrir y guardar circuitos.
- Ver el esquema como imagen y leer conexiones, componentes y valores.
- Cambiar resistencias, bobinas y condensadores.
- Calcular el punto de operación, simular en el tiempo y obtener la respuesta en frecuencia.
- Ejecutar otros análisis SPICE de una lista permitida.

La tabla completa de herramientas está en el [README en inglés](README.md#what-it-can-do).

Prueba a pedirle:

- «Abre `examples/rc_lowpass.ms14` y calcula su frecuencia de corte. ¿Coincide con la teoría?»
- «Abre `examples/hartley.ms14`. ¿Qué circuito es y a qué frecuencia oscila?»
- «Duplica R1 y dime qué cambia. No lo guardes.»

## Cómo funciona

```
Asistente ──MCP/stdio──> servidor Python (64 bits) ──JSON──> PowerShell (32 bits) ──COM──> Multisim
```

La API de Multisim es una biblioteca COM de **32 bits** y un Python de 64 bits no puede cargarla. El servidor arranca el
PowerShell de 32 bits que trae Windows y se comunica con él mediante JSON.

## Instalación

Necesitas Windows, NI Multisim 14.x con licencia y Python 3.10 o posterior. Probado con Multisim 14.1.

```powershell
git clone https://github.com/antonionzdev/multisim-mcp.git
cd multisim-mcp
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
claude mcp add --scope user multisim -- "$PWD\.venv\Scripts\python.exe" -m multisim_mcp
```

## Límites

- Por MCP no se pueden colocar piezas ni cables; solo cambiar valores de R, L y C.
- Trabaja en una sesión de Multisim en segundo plano: solo ve lo guardado en disco y no se mueve nada en tu pantalla.
- `generator/` sí crea esquemas completos escribiendo el archivo `.ms14`, pero es experimental, solo conoce las piezas de
  sus plantillas y no está conectado al servidor MCP.

## Licencia

Código bajo [licencia MIT](LICENSE), hecho por antonionzdev con Claude Code. Los
símbolos y modelos incluidos en los `.ms14` proceden de la biblioteca de Multisim y no están cubiertos por ella.
Proyecto independiente, sin relación con NI ni Anthropic.
