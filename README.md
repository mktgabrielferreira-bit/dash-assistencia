# Dashboard de Assistência

Aplicação Streamlit com quatro seções. **Resumo** reúne os indicadores para as reuniões da diretoria. **Suporte** analisa chamados e chats do Tiflux, com filtros de SLA, cliente e responsável. **Agendamentos** reúne o calendário, as instalações e os atendimentos técnicos. **Cadastrar** recebe os dois tipos de arquivo.

## Reuniões mensais e quinzenais

Use **Mês anterior** ou **Quinzena anterior** para comparar dois períodos encerrados. As quinzenas vão do dia 1 ao 15 e do dia 16 ao último dia do mês. **Este mês** e **Esta quinzena** comparam os dias transcorridos até hoje com o início do período anterior, respeitando a duração de cada período. **Últimos 15 dias** e **Últimos 30 dias** são intervalos móveis. As datas seguem o horário de São Paulo.

O painel abre no mês corrente quando há registros. Se a última atividade ocorreu no mês anterior, abre nesse mês. Para históricos mais antigos, abre em **Todo o período**.

- **Volume** soma chamados, chats, agendamentos, instalações e atendimentos técnicos. Um mesmo caso pode ter mais de um registro. Os filtros usam a abertura do chamado, o início do chat, a data reservada ou a data do serviço. Os resultados refletem o último status importado desses registros.
- **Nota média** considera cada avaliação de 1 a 5 dos chamados e chats com o mesmo peso. A base indica quantas avaliações entraram na média.
- **Suporte** soma chats e tickets. A primeira resposta usa a primeira mensagem do chat ou o primeiro atendimento do ticket. A resolução mede o tempo corrido entre a abertura e a finalização dos registros fechados. A média geral usa a quantidade de tempos válidos de cada canal. Tempos ausentes ou negativos ficam fora da média.
- **Instalações** e **Visitas e atendimentos técnicos** mostram o volume total, a quantidade concluída e a duração média dos concluídos em cada modalidade. Os atendimentos técnicos também aparecem por tipo. Reservas têm contagem própria nos comparativos.
- **Clientes** mostra os cinco maiores volumes de suporte e os cinco maiores volumes de tickets abertos no intervalo, inclusive os já fechados. Os rankings agrupam nomes ignorando caixa e espaços excedentes, e excluem os registros sem identificação.
- **Tipos de suporte** mostra os cinco assuntos mais frequentes dos chats e as cinco naturezas mais frequentes dos tickets. Ative **Mostrar todos os tipos de suporte** para abrir a lista completa. Os casos sem classificação aparecem separadamente.
- **Solução no prazo** considera os chamados com resultado de SLA definido. **Com solução vencida** conta chamados em aberto cujo prazo passou na data de referência da importação.

## Organização do projeto

- `app.py` inicia o Streamlit, autentica o acesso e controla a navegação.
- `assistencia/painel/` reúne as telas, os componentes e os estilos do Resumo.
- `assistencia/dados/` contém o esquema das planilhas, os validadores e a importação.
- `assistencia/` também reúne normalização, filtros de período, análises e indicadores.
- `assets/`, `scripts/` e `tests/` guardam, respectivamente, a identidade visual, as ferramentas de migração e os testes.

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
- `suporte` preserva os nomes já padronizados dos campos Tiflux e identifica cada linha por tipo e procedência. Os sete destinos de hiperlinks das fontes ficam nas colunas `link_cdn` e `link_descricao_resumida`, além dos textos originais. A normalização e o mapeamento completo por cabeçalho estão reproduzíveis em `assistencia/dados/schema.py` e `scripts/migrar_base.py`.
- `importacoes` é nova. Guarda `importado_em`, `fonte`, `arquivo`, `inseridos`, `atualizados`, `ignorados` e `rejeitados`.
- As 1.980 fórmulas de duração foram adaptadas para as novas posições de início e término e tiveram os resultados comparados com os da origem. Linhas sem data e campos legados permanecem na planilha. Indicadores operacionais usam apenas registros com data. Os formatos e controles de preenchimento manual das abas antigas ficam no backup, cujo SHA-256 é `927d982780cd01e7a6681f265f2748fe07c846981fb5e4fbf2e71600e0b6c1b0`.

## Contratos de importação

**Dados NextQS.** O modelo oficial é `arquivos/modelo_agendamentos.csv`. Tem 50 cabeçalhos exatos, CSV UTF-8 separado por vírgula, datas no formato `DD/MM/AAAA HH:mm`, durações `HH:mm` e hífen como ausência de valor. O parser também aceita variações de separador e codificação já atendidas pelo projeto. A ordem das colunas pode variar. Identificadores, CNPJ e campos de texto são gravados como texto. A chave principal combina unidade, fila, senha e data de geração. Uma reserva anterior é vinculada ao atendimento por unidade, agenda e datas de reserva quando há uma única correspondência. Registros sem reserva continuam armazenados e ficam fora da contagem de agendamentos.

**Dados Tiflux.** O contrato anterior é o XLSX com abas `Tickets` e `Chats`. Os campos exigidos e as regras de SLA, datas, IDs e avaliações estão em `assistencia/dados/tiflux.py`. A chave é `ticket_id` para chamados e `chat_id` para chats. Durações aceitam valores numéricos ou texto com vírgula decimal. Uma versão de Tiflux mais antiga é ignorada quando as duas referências são conhecidas. A validação da migração usou arquivos de teste e um XLSX reconstruído em memória a partir dos 768 registros históricos. Há 19 IDs de chamados referenciados por chats e ausentes na base histórica. Esses chats foram preservados.

Linhas idênticas são ignoradas e duplicatas conflitantes detêm a importação. A atualização preserva valores quando o arquivo omite o campo ou o deixa vazio. Cada gravação aplica os dados e o log no mesmo lote. A trava de escrita coordena sessões no mesmo processo Streamlit. Evite editar a planilha paralelamente a uma importação. Arquivos inválidos são recusados por inteiro.

## Validação local

`python -m unittest discover -s tests -v` verifica períodos, indicadores, inserções, atualizações, reimportação, duplicidades, preservação de campos, entradas inválidas e falha do lote. Para comparar a migração, execute `python scripts/migrar_base.py CAMINHO_DO_BACKUP --verify CAMINHO_DA_MIGRADA`.
