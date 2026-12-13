# Example answers

The three example scenarios from the assignment, answered by the service with the models in config/selected.yaml. Every citation passed the verifier (the quote is on that page of that document). Regenerate with `python scripts/run_examples.py`.

## Example 1

**Scenario:** A stockbroker wants to let its retail clients run their own Python strategies through its trading API. What must it do?

**Plan**
- Stockbrokers may provide their clients with API access to their trading systems.
  - Why: Permits the broker to give clients API access for running strategies.
  - Citations: 11_NSE_2026-04-30_Trading-Software-Circular.pdf p.41: "Stockbrokers may provide their clients with API access to their trading systems."; 03_NSE_2025-05-05_Implementation-Standards.pdf p.2: "Stockbrokers may provide their clients with API access to their trading systems."
- To gain access, clients must mandatorily provide the stockbroker with a static IP address(es) which will be mapped to the API keys from which they will connect to the broker's trading platform via API.
  - Why: Establishes connection identification requirements.
  - Citations: 11_NSE_2026-04-30_Trading-Software-Circular.pdf p.41: "To gain access, clients must mandatorily provide the stockbroker with a static IP address(es) which will be mapped to the API keys from which they will connect to the broker's trading platform via API."; 03_NSE_2025-05-05_Implementation-Standards.pdf p.2: "To gain access, clients must mandatorily provide the stockbroker with a static IP address(es) which will be 2."
- All the strategies shall be run on the brokers servers.
  - Why: Mandates hosting requirements for strategies.
  - Citations: 09_NSE_2025-11-03_Retail-Algo-FAQ.pdf p.2: "all the strategies shall be run on the brokers servers."
- Members desirous of providing Services through Algo Provider or API shall be required to fulfil the Base Minimum Capital (BMC) requirement as applicable for Category 4 – All trading members/ Brokers with Algo.
  - Why: Sets capital requirements for providing API services.
  - Citations: 11_NSE_2026-04-30_Trading-Software-Circular.pdf p.45: "Members desirous of providing Services through Algo Provider or API shall be required to fulfil the Base Minimum Capital (BMC) requirement as applicable for Category 4 – "All trading members/ Brokers with Algo"; 11_NSE_2026-04-30_Trading-Software-Circular.pdf p.64: "For the purpose of provision of algo trading through Client Direct API – "444444444444", brokers shall be the principal while algo provider shall act as its agent, while using the API provided by the broker."

**Not allowed**
- Allowing open APIs for clients.
  - Alternative: Provide access only through a unique vendor client specific API key and static IP whitelisted by the broker.
  - Citations: 03_NSE_2025-05-05_Implementation-Standards.pdf p.6: "Brokers shall be required to put in place system, processes and policies to ensure that open APIs are not permitted, and access is being provided only through a unique vendor client specific API key and static IP whitelisted by the broker for retail users and unique vendor API key and whitelisted IP for algo providers to ensure identification and traceability of algo provider and the end user i.e."
- Crossing trades of their clients with each other while providing API /Algo Provider facility for routing client orders.
  - Alternative: Route client orders without crossing trades between clients.
  - Citations: 11_NSE_2026-04-30_Trading-Software-Circular.pdf p.45: "Trading members providing API /Algo Provider facility for routing client orders shall not be allowed to cross trades of their clients with each other."; 11_NSE_2026-04-30_Trading-Software-Circular.pdf p.64: "For the purpose of provision of algo trading through Client Direct API – "444444444444", brokers shall be the principal while algo provider shall act as its agent, while using the API provided by the broker."
- Brokers shall be required to put in place system, processes and policies to ensure that open APIs are not permitted, and access is being provided only through a unique vendor client specific API key and static IP whitelisted by the broker for retail users.
  - Alternative: Ensures traceability and security of retail user API access.
  - Citations: 03_NSE_2025-05-05_Implementation-Standards.pdf p.6: "Brokers shall be required to put in place system, processes and policies to ensure that open APIs are not permitted, and access is being provided only through a unique vendor client specific API key and static IP whitelisted by the broker for retail users and unique vendor API key and whitelisted IP for algo providers to ensure identification and traceability of algo provider and the end user i.e."; 07_NSE_2025-07-22_Annexure-9_Client-Terms.docx p.1: "Where the client accesses or proposes to access the Broker's API/ALGO PROVIDER platform through external applications, including but not restricted to services of third party service provider(s), own application(s), etc., the client shall ensure that such applications have adequate security features including but not limited to access controls, password protection etc;"

**Open questions**
- (none)

Usage: cost $0.003419, 3877 input / 950 output tokens, 16.1 s, models: query=local-medium, draft=gemini-lite

## Example 2

**Scenario:** A research analyst wants to sell a strategy whose logic is hidden from subscribers and that places orders for them automatically, through several brokers. How can this be done compliantly?

**Plan**
- For Black box Algos, the algo provider shall register as a Research Analyst and maintain a detailed research report for each such algo and confirm to the exchanges that such report has been maintained.
  - Why: The research analyst wants to deploy a black box strategy whose logic is hidden from subscribers, which requires registering as a Research Analyst and maintaining research reports.
  - Citations: 11_NSE_2026-04-30_Trading-Software-Circular.pdf p.52: "Register as a Research Analyst and maintain a detailed research report for each such algo and confirm to the exchanges that such report has been maintained."; 01_SEBI_2025-02-04_Retail-Algo-Framework.pdf p.5: "Black box6 Algos – For Algos in category (ii), the algo provider shall:  Register as a Research Analyst and maintain a detailed research report for each such algo and confirm to the exchanges that such report has been maintained."
- In case of any change in the logic governing the algo, register such algo as a fresh algo and maintain a detailed research report.
  - Why: Any modifications to the hidden strategy logic require fresh registration and report maintenance.
  - Citations: 11_NSE_2026-04-30_Trading-Software-Circular.pdf p.52: "In case of any change in the logic governing the algo, register such algo as a fresh algo and maintain a detailed research report."; 05_NSE_2025-07-22_Annexure-I_Operational-Modalities.pdf p.15: "In case of any change in the logic governing the algo, register such algo as a fresh algo and maintain a detailed research report."

**Not allowed**
- An Algo Provider hosting black box algos of multiple third-party RAs.
  - Alternative: Any RA wishing to deploy any Black Box Algo shall be required to become an Algo Provider before being able to provide a Black Box Algo.
  - Citations: 09_NSE_2025-11-03_Retail-Algo-FAQ.pdf p.2: "Hence, the Algo Provider hosting black box algos of multiple third -party RAs is not possible."; 07_NSE_2025-07-22_Annexure-9_Client-Terms.docx p.1: "Where the client accesses or proposes to access the Broker's API/ALGO PROVIDER platform through external applications, including but not restricted to services of third party service provider(s), own application(s), etc., the client shall ensure that such applications have adequate security features including but not limited to access controls, password protection etc;"

**Open questions**
- (none)

Usage: cost $0.002143, 3915 input / 428 output tokens, 9.6 s, models: query=local-medium, draft=gemini-lite

## Example 3

**Scenario:** A fintech app with no SEBI registration wants to place orders for its users through a broker's API using one shared API key. Is this possible, and if not, what is the nearest compliant setup?

**Plan**
- (none)

**Not allowed**
- Placing orders through a broker's API using one shared API key for multiple users.
  - Alternative: Access must be provided only through a unique vendor client specific API key and static IP whitelisted by the broker.
  - Citations: 03_NSE_2025-05-05_Implementation-Standards.pdf p.6: "Brokers shall be required to put in place system, processes and policies to ensure that open APIs are not permitted, and access is being provided only through a unique vendor client specific API key and static IP whitelisted by the broker for retail users and unique vendor API key and whitelisted IP for algo providers to ensure identification and traceability of algo provider and the end user i.e."; 11_NSE_2026-04-30_Trading-Software-Circular.pdf p.41: "When the clients have taken multiple API keys, the broker will ensure that nonregistered algos are run only through one of the predefined API keys."
- Brokers shall ensure that open APIs are not permitted, and access is being provided only through a unique vendor client specific API key and static IP whitelisted by the broker for retail users and unique vendor API key and whitelisted IP for algo providers to ensure identification and traceability of algo provider and the end user i.e. investor.
  - Alternative: Ensures unique identification and traceability of the end user and algo provider instead of sharing an API key.
  - Citations: 03_NSE_2025-05-05_Implementation-Standards.pdf p.6: "Brokers shall be required to put in place system, processes and policies to ensure that open APIs are not permitted, and access is being provided only through a unique vendor client specific API key and static IP whitelisted by the broker for retail users and unique vendor API key and whitelisted IP for algo providers to ensure identification and traceability of algo provider and the end user i.e."; 11_NSE_2026-04-30_Trading-Software-Circular.pdf p.46: "Trading members shall be required to put in place system, processes and policies to ensure that open API are not permitted, and access is being provided only through a unique client specific API key and static IP whitelisted by the broker to ensure identification and traceability the end user i.e."

**Open questions**
- (none)

Usage: cost $0.002187, 4003 input / 440 output tokens, 9.6 s, models: query=local-medium, draft=gemini-lite
