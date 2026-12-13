# Example answers

The three example scenarios from the assignment, answered by the service with the models in config/selected.yaml. Every citation passed the verifier (the quote is on that page of that document). Regenerate with `python scripts/run_examples.py`.

## Example 1

**Scenario:** A stockbroker wants to let its retail clients run their own Python strategies through its trading API. What must it do?

**Plan**
- Stockbrokers may provide their clients with API access to their trading systems.
  - Why: To allow clients to use trading APIs.
  - Citations: 11_NSE_2026-04-30_Trading-Software-Circular.pdf p.41: "Stockbrokers may provide their clients with API access to their trading systems."; 03_NSE_2025-05-05_Implementation-Standards.pdf p.2: "Stockbrokers may provide their clients with API access to their trading systems."
- To gain access, clients must mandatorily provide the stockbroker with a static IP address(es) which will be mapped to the API keys from which they will connect to the broker's trading platform via API.
  - Why: To secure API access through whitelisted IP mapping.
  - Citations: 11_NSE_2026-04-30_Trading-Software-Circular.pdf p.41: "To gain access, clients must mandatorily provide the stockbroker with a static IP address(es) which will be mapped to the API keys from which they will connect to the broker's trading platform via API."; 03_NSE_2025-05-05_Implementation-Standards.pdf p.2: "To gain access, clients must mandatorily provide the stockbroker with a static IP address(es) which will be 2."
- Trading Member to authenticate access to API through two factor authentication
  - Why: To ensure login security.
  - Citations: 05_NSE_2025-07-22_Annexure-I_Operational-Modalities.pdf p.12: "Trading Member to authenticate access to API through two factor authentication"; 07_NSE_2025-07-22_Annexure-9_Client-Terms.docx p.1: "Where the client accesses or proposes to access the Broker's API/ALGO PROVIDER platform through external applications, including but not restricted to services of third party service provider(s), own application(s), etc., the client shall ensure that such applications have adequate security features including but not limited to access controls, password protection etc;"
- TM will be provided algo ID for the application and it will also be tagged with a specific algo Provider.
  - Why: To identify and tag orders.
  - Citations: 05_NSE_2025-07-22_Annexure-I_Operational-Modalities.pdf p.10: "TM will be provided algo ID for the application and it will also be tagged with a specific algo Provider."; 07_NSE_2025-07-22_Annexure-9_Client-Terms.docx p.1: "The client shall ensure that no person authorized by them to place orders through API/ALGO PROVIDER facility provided by the broker has been / is involved in any adverse action by any regulatory authorities in any jurisdiction."
- It shall be the responsibility of the broker to ensure that only clients who fulfil the eligibility criteria are permitted to use the API /Algo Provider facility.
  - Why: To restrict API usage to eligible users.
  - Citations: 05_NSE_2025-07-22_Annexure-I_Operational-Modalities.pdf p.12: "It shall be the responsibility of the broker to ensure that only clients who fulfil the eligibility criteria are permitted to use the API /Algo Provider facility."; 07_NSE_2025-07-22_Annexure-9_Client-Terms.docx p.1: "The client shall ensure that API/ALGO PROVIDER facility provided by the Broker is used only to execute the trades of the client and shall not be used for transactions on behalf of any other person / entity."
- The broker shall be fully responsible and liable for all orders emanating through their API /Algo Provider systems.
  - Why: To establish liability and undertakings.
  - Citations: 05_NSE_2025-07-22_Annexure-I_Operational-Modalities.pdf p.12: "The broker shall be fully responsible and liable for all orders emanating through their API /Algo Provider systems."; 07_NSE_2025-07-22_Annexure-9_Client-Terms.docx p.2: "The client is fully aware of the risks of transmitting orders to the Broker's API/ALGO PROVIDER facility through vendor systems or service providers and the Broker is not responsible for such risks."
- Orders per second threshold: Algos developed by tech-savvy retail investors themselves, using programming knowledge, shall also be registered with the Exchange, through their broker, only if they cross the specified order per second threshold.
  - Why: A point the documents require for this kind of setup; the drafted plan did not cover it.
  - Citations: 11_NSE_2026-04-30_Trading-Software-Circular.pdf p.40: "Algos developed by tech-savvy retail investors themselves, using programming knowledge, shall also be registered with the Exchange, through their broker, only if they cross the specified order per second threshold."

**Not allowed**
- (none)

**Open questions**
- (none)

Usage: cost $0.002790, 4075 input / 675 output tokens, 17.3 s, models: query=local-medium, draft=gemini-lite

## Example 2

**Scenario:** A research analyst wants to sell a strategy whose logic is hidden from subscribers and that places orders for them automatically, through several brokers. How can this be done compliantly?

**Plan**
- Register as a Research Analyst and maintain a detailed research report for each such algo and confirm to the exchanges that such report has been maintained.
  - Why: The research analyst must register and maintain reports for black box algos.
  - Citations: 11_NSE_2026-04-30_Trading-Software-Circular.pdf p.52: "Register as a Research Analyst and maintain a detailed research report for each such algo and confirm to the exchanges that such report has been maintained."; 01_SEBI_2025-02-04_Retail-Algo-Framework.pdf p.5: "Black box6 Algos – For Algos in category (ii), the algo provider shall:  Register as a Research Analyst and maintain a detailed research report for each such algo and confirm to the exchanges that such report has been maintained."
- In case of any change in the logic governing the algo, register such algo as a fresh algo and maintain a detailed research report.
  - Why: Fresh registration is required for any logic changes.
  - Citations: 11_NSE_2026-04-30_Trading-Software-Circular.pdf p.52: "In case of any change in the logic governing the algo, register such algo as a fresh algo and maintain a detailed research report."; 05_NSE_2025-07-22_Annexure-I_Operational-Modalities.pdf p.15: "In case of any change in the logic governing the algo, register such algo as a fresh algo and maintain a detailed research report."

**Not allowed**
- An Algo Provider hosting black box algos of multiple third-party RAs
  - Alternative: Any RA wishing to deploy any Black Box Algo shall be required to become an Algo Provider before being able to provide a Black Box Algo
  - Citations: 09_NSE_2025-11-03_Retail-Algo-FAQ.pdf p.2: "Thus, any RA wishing to deploy any Black Box Algo shall be required to become an Algo Provider before being able to provide a Black Box Algo."; 07_NSE_2025-07-22_Annexure-9_Client-Terms.docx p.1: "Where the client accesses or proposes to access the Broker's API/ALGO PROVIDER platform through external applications, including but not restricted to services of third party service provider(s), own application(s), etc., the client shall ensure that such applications have adequate security features including but not limited to access controls, password protection etc;"

**Open questions**
- (none)

Usage: cost $0.002123, 4051 input / 406 output tokens, 4.9 s, models: query=local-medium, draft=gemini-lite

## Example 3

**Scenario:** A fintech app with no SEBI registration wants to place orders for its users through a broker's API using one shared API key. Is this possible, and if not, what is the nearest compliant setup?

**Plan**
- For the purpose of provision of algo trading through APIs, brokers shall be the principal while any algo provider or fintech/vendor shall act as its agent, while using the API provided by the broker.
  - Why: To establish the proper agency relationship between the broker and the fintech vendor.
  - Citations: 11_NSE_2026-04-30_Trading-Software-Circular.pdf p.40: "For the purpose of provision of algo trading through APIs, brokers shall be the principal while any algo provider or fintech/vendor (hereinafter referred to as "Algo Provider") shall act as its agent, while using the API provided by the broker."; 03_NSE_2025-05-05_Implementation-Standards.pdf p.6: "Brokers shall be required to put in place system, processes and policies to ensure that open APIs are not permitted, and access is being provided only through a unique vendor client specific API key and static IP whitelisted by the broker for retail users and unique vendor API key and whitelisted IP for algo providers to ensure identification and traceability of algo provider and the end user i.e."
- The need for static IP is mandatory for API access for client generated algos and for algos generated via empanelled algo provider(s) using Vendor API Key or by the broker.
  - Why: To mandate the static IP requirement for vendor-provided or empanelled algo access.
  - Citations: 11_NSE_2026-04-30_Trading-Software-Circular.pdf p.41: "The need for static IP is mandatory for API access for client generated algos and for algos generated via empanelled algo provider(s) using Vendor API Key or by the broker."; 03_NSE_2025-05-05_Implementation-Standards.pdf p.2: "The need for static IP is mandatory for API access for client generated algos and for algos generated via empanelled algo provider(s) using Vendor API Key or by the broker."
- Login security: System shall authenticate client access to API /Algo Provider through two factor authentication.
  - Why: A point the documents require for this kind of setup; the drafted plan did not cover it.
  - Citations: 05_NSE_2025-07-22_Annexure-I_Operational-Modalities.pdf p.11: "System shall authenticate client access to API /Algo Provider through two factor authentication."
- Empanelment as algo provider: All algorithm (Algo) providers must be empanelled with exchanges in accordance with the guidelines set by each exchange.
  - Why: A point the documents require for this kind of setup; the drafted plan did not cover it.
  - Citations: 03_NSE_2025-05-05_Implementation-Standards.pdf p.4: "All algorithm (Algo) providers must be empanelled with exchanges in accordance with the guidelines set by each exchange."

**Not allowed**
- Using one shared API key to place orders for multiple users through a broker's API.
  - Alternative: Access must be provided only through a unique vendor client specific API key and static IP whitelisted by the broker.
  - Citations: 11_NSE_2026-04-30_Trading-Software-Circular.pdf p.46: "Trading Member shall not permit open APIs and allow access only through a unique vendor client specific API key and static IP whitelisted by the broker to ensure identification and traceability of the end user (i.e."; 03_NSE_2025-05-05_Implementation-Standards.pdf p.6: "Brokers shall be required to put in place system, processes and policies to ensure that open APIs are not permitted, and access is being provided only through a unique vendor client specific API key and static IP whitelisted by the broker for retail users and unique vendor API key and whitelisted IP for algo providers to ensure identification and traceability of algo provider and the end user i.e."
- Trading members shall not permit open APIs and allow access only through a unique vendor client specific API key and static IP whitelisted by the broker to ensure identification and traceability of the algo provider and the end user.
  - Alternative: This ensures identification and traceability of both the algo provider and the end user instead of using a shared key.
  - Citations: 11_NSE_2026-04-30_Trading-Software-Circular.pdf p.46: "Trading Member shall not permit open APIs and allow access only through a unique vendor client specific API key and static IP whitelisted by the broker to ensure identification and traceability of the end user (i.e."; 05_NSE_2025-07-22_Annexure-I_Operational-Modalities.pdf p.12: "Trading Member shall not permit open APIs and allow access only through a unique vendor client specific API key and static IP whitelisted by the broker to ensure identification and traceability of the algo provider and the end user (i.e."

**Open questions**
- (none)

Usage: cost $0.004967, 7952 input / 1083 output tokens, 8.7 s, models: query=local-medium, draft=gemini-lite, draft=gemini-lite
