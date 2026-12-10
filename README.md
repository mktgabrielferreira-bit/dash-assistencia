# Dashboard de Assistência

Aplicação Streamlit com quatro seções. **Resumo** acompanha o volume da operação, os status e a evolução mensal. **Suporte** analisa chamados e chats do Tiflux, com filtros de SLA, cliente e responsável. **Agendamentos** reúne o calendário, as instalações e os atendimentos técnicos. **Cadastrar** recebe os dois tipos de arquivo.

## Ativação da nova base

1. Importe `planilha_principal_migrada.xlsx` como uma nova planilha do Google Sheets. Mantenha a base anterior e o backup até conferir a nova.
2. Compartilhe a nova planilha como editora com a conta de serviço já configurada em `google_service_account`.
3. Configure `spreadsheet_id` com o ID da nova planilha e `app_password` com a senha de acesso nos secrets do Streamlit. O nome legado `SENHA_DASH` também é aceito. Sem senha configurada, o painel permanece bloqueado.
4. Publique o código junto da troca de base. Confira **Resumo**, **Suporte** e **Agendamentos** antes de iniciar as importações.

Para abrir a planilha migrada em uma prévia local de leitura, configure a senha em `.streamlit/secrets.toml`, defina `ASSISTENCIA_XLSX` com o caminho absoluto e execute `streamlit run app.py`. Para importar, execute o projeto com o Google Sheets configurado. Instale as versões de `requirements.txt` no ambiente do projeto.

## Abas e colunas migradas

| Aba original | Destino | Tipo de registro | Linhas preservadas |
|---|---|---|---:|
| `agendamentos_nextqs` | `agendamentos` | `agendamento` | 45 |
| `instalacoes` | `agendamentos` | `instalacao` | 1.236 |
| `atendimentos` | `agendamentos` | `atendimento` | 1.060 |
| `tiflux-ticket` | `suporte` | `ticket` | 378 |
| `tiflux-chat` | `suporte` | `chat` | 390 |

- `agendamentos` reúne as colunas das três fontes operacionais, com `registro_id`, `tipo_registro`, `empresa`, `origem_registro` e `linha_origem`. O histórico operacional recebeu a empresa NextQS, em linha com o escopo do painel anterior.
- Nomes internos usam minúsculas, sem acentos, com palavras separadas por sublinhado. Por exemplo, `Reservado para` vira `reservado_para`, `Tempo de Atendimento (HH:mm)` vira `tempo_de_atendimento_hh_mm` e `Duração` vira `duracao`. Colunas equivalentes como `Motivo reagendamento` e `Motivo Reagendamento` compartilham a coluna `motivo_reagendamento`, preservando o valor de cada linha.
- `suporte` preserva os nomes já padronizados dos campos Tiflux e identifica cada linha por tipo e procedência. Os sete destinos de hiperlinks das fontes ficam nas colunas `link_cdn` e `link_descricao_resumida`, além dos textos originais. A normalização e o mapeamento completo por cabeçalho estão reproduzíveis em `schema.py` e `scripts/migrar_base.py`.
- `importacoes` é nova. Guarda `importado_em`, `fonte`, `arquivo`, `inseridos`, `atualizados`, `ignorados` e `rejeitados`.
- As 1.980 fórmulas de duração foram adaptadas para as novas posições de início e término e tiveram os resultados comparados com os da origem. Linhas sem data e campos legados permanecem na planilha. Indicadores operacionais usam apenas registros com data. Os formatos e controles de preenchimento manual das abas antigas ficam no backup, cujo SHA-256 é `927d982780cd01e7a6681f265f2748fe07c846981fb5e4fbf2e71600e0b6c1b0`.

## Contratos de importação

**Dados NextQS.** O modelo oficial é `arquivos/modelo_agendamentos.csv`. Tem 50 cabeçalhos exatos, CSV UTF-8 separado por vírgula, datas no formato `DD/MM/AAAA HH:mm`, durações `HH:mm` e hífen como ausência de valor. O parser também aceita variações de separador e codificação já atendidas pelo projeto. A ordem das colunas pode variar. Identificadores, CNPJ e campos de texto são gravados como texto. A chave principal combina unidade, fila, senha e data de geração. Uma reserva anterior é vinculada ao atendimento por unidade, agenda e datas de reserva quando há uma única correspondência. Registros sem reserva continuam armazenados e ficam fora da contagem de agendamentos.

**Dados Tiflux.** O contrato anterior é o XLSX com abas `Tickets` e `Chats`. Os campos exigidos e as regras de SLA, datas, IDs e avaliações estão em `tiflux.py`. A chave é `ticket_id` para chamados e `chat_id` para chats. Durações aceitam valores numéricos ou texto com vírgula decimal. Uma versão de Tiflux mais antiga é ignorada quando as duas referências são conhecidas. O projeto contém a base histórica Tiflux, porém não contém um arquivo de exportação original separado. A validação usou arquivos de teste e um XLSX reconstruído em memória a partir dos 768 registros históricos. Há 19 IDs de chamados referenciados por chats e ausentes na base histórica. Esses chats foram preservados.

Linhas idênticas são ignoradas e duplicatas conflitantes detêm a importação. A atualização preserva valores quando o arquivo omite o campo ou o deixa vazio. Cada gravação aplica os dados e o log no mesmo lote. A trava de escrita coordena sessões no mesmo processo Streamlit. Evite editar a planilha paralelamente a uma importação. Arquivos inválidos são recusados por inteiro.

## Validação local

`python -m unittest discover -s tests -v` verifica inserções, atualizações, reimportação, duplicidades, preservação de campos, entradas inválidas e falha do lote. Para comparar a migração, execute `python scripts/migrar_base.py CAMINHO_DO_BACKUP --verify CAMINHO_DA_MIGRADA`.
