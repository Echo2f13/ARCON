# The baseline, 30 December 2026

Measured on the PC before the changes of the optimization plan. Two runs each.

| What | First run | Second run |
| --- | --- | --- |
| Requests turned into the right step | 114 of 115 | 114 of 115 |
| Requests the cloud did not answer in time | 0 | 0 |
| Requests known by heart, without the cloud | 45 | 45 |
| Reading a request in the cloud, middle | 1.44 s | 1.38 s |
| Reading a request in the cloud, slowest tenth from | 2.46 s | 2.88 s |
| Words made up from 10 minutes of made noise | 11, all from humming | 11, all from humming |
| Real thanks heard | 20 of 20 | 20 of 20 |
| Wrong words of 100, close | 0.0 | 0.0 |
| Wrong words of 100, across a room | 3.1 | 3.1 |
| Writing down a sentence, middle | 0.23 s | 0.23 s |

Wrong in both runs: "Go back" on the phone.
The requests are clean single sentences, so this says nothing about misheard words or about whether a step then works.
The reading times depend on how busy the free cloud service is. On the same evening it did not answer at all for some minutes.

From the logs of real talks on 28 and 29 December: ARCON's first sound came after 0.97 s in the middle, after 2.65 s or
more in the slowest tenth.

Not measured yet: how often the name is heard, words made up from the real room, and battery per hour on the phone.

## 31 December 2026, 03:00

NVIDIA's main model answered "404 Not Found" during the night. The same requests, without and with another model taking over:

| What | The PC's small model instead | nemotron-3-ultra-550b-a55b takes over |
| --- | --- | --- |
| Requests turned into the right step | 102 of 118 | 115 of 118 |
| Reading a request, middle | 3.01 s | 0.85 s |
| Reading a request, slowest tenth from | 3.6 s | 1.29 s |

One of the three misses was an outdated expectation (backups now have an answer of their own). Follow-up questions about ten
made-up documents, answered on the PC: 38 of 40 at first, both misses mended (8 of 8 on those two documents); 0.5 s in the middle.
