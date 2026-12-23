// Made-up cases for trying the page before the backend exists. The customers, merchants, and numbers
// aren't real, and they aren't from the project's dataset either.
//
// Each case has the same shape the API should return: a transaction and a result. The answers are
// what the chat says about that case. True labels are in sample-answers.js. The picks lists give
// some of them away, which is fine for samples, but the API's responses can't include them.
//
// Keep this as plain JSON after the equals sign, because the tests read it.
window.FRAUDLENS_SAMPLES = {
  "cases": [
    {
      "transaction": {
        "transaction_id": "5b0c7e19d2a84f63b1e7a90c4d28f316",
        "transacted_at": "2020-12-04T23:12:41",
        "amount": 892.16,
        "merchant": "Larkmoor Outfitters",
        "category": "shopping_net",
        "is_online": true,
        "distance_from_home_km": null,
        "card_last4": "4417",
        "customer_id": "C3F81A07B2E",
        "customer_name": "Marisol Kent",
        "home_city": "Bend",
        "home_state": "OR",
        "ip_address": "203.0.113.58",
        "device_id": "dev_7c1e90ab42d6"
      },
      "result": {
        "decision": "refer",
        "model_decision": "refer",
        "model_available": true,
        "score": 0.871,
        "cutoffs": {
          "refer": 0.113,
          "decline": 0.96
        },
        "reasons": [
          {
            "source": "rule",
            "code": "large_for_customer",
            "text": "Amount is $500 or more and at least 10 times this customer's average"
          },
          {
            "source": "rule",
            "code": "large_late_night",
            "text": "Purchase of $500 or more between 10 PM and 4 AM"
          },
          {
            "source": "model",
            "code": "amount",
            "text": "Amount of $892.16 is far above this customer's normal (11.4 times their average)"
          },
          {
            "source": "model",
            "code": "time",
            "text": "Purchase was made late at night (around 11 PM)"
          },
          {
            "source": "model",
            "code": "pace",
            "text": "The card was already used 3 times in the past hour"
          }
        ]
      },
      "answers": {
        "Why was this referred?": {
          "answer": "The model scored it 0.871, which is in the range that goes to an analyst. The biggest reason was the amount: $892.16 is 11.4 times this customer's average. It was also made around 11 PM, and the card had been used 3 times in the hour before.\n\nTwo rules flagged it as well, one for the size of the purchase and one for a large purchase late at night.",
          "queries": [
            {
              "name": "Score and reasons for this transaction",
              "rows": 1
            }
          ]
        },
        "What other transactions look like this one?": {
          "answer": "I found 6 online shopping purchases over $500 made between 10 PM and 4 AM on other cards in the past 90 days. 5 were later confirmed as fraud and 1 was legitimate.",
          "queries": [
            {
              "name": "Similar transactions by type, amount, and time",
              "rows": 6
            }
          ]
        },
        "Who else has used this device?": {
          "answer": "Two other customers used this device in the past week, C90B2D6E41F and C5A7734C0D8. They made 4 purchases between them, and 3 were confirmed as fraud.",
          "queries": [
            {
              "name": "Transactions by device",
              "rows": 4
            }
          ]
        }
      }
    },
    {
      "transaction": {
        "transaction_id": "c81f4a6720de4b95a3c60f7be915d248",
        "transacted_at": "2020-12-09T02:26:08",
        "amount": 318.4,
        "merchant": "Fennimore Market",
        "category": "grocery_pos",
        "is_online": false,
        "distance_from_home_km": 61.3,
        "card_last4": "9026",
        "customer_id": "CB24D6F9013",
        "customer_name": "Theo Lindqvist",
        "home_city": "Salida",
        "home_state": "CO",
        "ip_address": null,
        "device_id": null
      },
      "result": {
        "decision": "decline",
        "model_decision": "decline",
        "model_available": true,
        "score": 0.998,
        "cutoffs": {
          "refer": 0.113,
          "decline": 0.96
        },
        "reasons": [
          {
            "source": "model",
            "code": "amount_vs_category",
            "text": "Amount is 4.2 times what this customer usually spends on store groceries"
          },
          {
            "source": "model",
            "code": "time",
            "text": "Purchase was made late at night (around 2 AM)"
          },
          {
            "source": "model",
            "code": "recent_spending",
            "text": "The card had already spent $964 in the past 24 hours and $1,207 in the past 7 days"
          }
        ]
      },
      "answers": {
        "Why was this declined?": {
          "answer": "The model scored it 0.998, above the 0.960 cutoff for an automatic decline. $318.40 is 4.2 times what this customer usually spends on store groceries, it was made around 2 AM, and the card had already spent $964 in the past 24 hours.\n\nNo rules fired, so this was the model's decision alone.",
          "queries": [
            {
              "name": "Score and reasons for this transaction",
              "rows": 1
            }
          ]
        },
        "What other transactions look like this one?": {
          "answer": "I found 14 store grocery purchases between $280 and $360 made between 10 PM and 4 AM on other cards in the past 90 days. 13 were later confirmed as fraud and 1 was legitimate.",
          "queries": [
            {
              "name": "Similar transactions by type, amount, and time",
              "rows": 14
            }
          ]
        }
      }
    },
    {
      "transaction": {
        "transaction_id": "2e96d0b3f7514c8892ad5e01c7b34f6a",
        "transacted_at": "2020-12-13T22:37:19",
        "amount": 684.5,
        "merchant": "Oakhurst Electronics",
        "category": "shopping_net",
        "is_online": true,
        "distance_from_home_km": null,
        "card_last4": "3380",
        "customer_id": "C71E0C4A95D",
        "customer_name": "Priya Raman",
        "home_city": "Decorah",
        "home_state": "IA",
        "ip_address": "198.51.100.24",
        "device_id": "dev_e2045bd8716f"
      },
      "result": {
        "decision": "refer",
        "model_decision": "approve",
        "model_available": true,
        "score": 0.046,
        "cutoffs": {
          "refer": 0.113,
          "decline": 0.96
        },
        "reasons": [
          {
            "source": "rule",
            "code": "large_late_night",
            "text": "Purchase of $500 or more between 10 PM and 4 AM"
          },
          {
            "source": "model",
            "code": "familiarity",
            "text": "The card was used at this merchant 2 times before"
          },
          {
            "source": "model",
            "code": "pace",
            "text": "The card wasn't used in the past 24 hours"
          }
        ]
      },
      "answers": {
        "Why was this referred?": {
          "answer": "A rule sent it to you: any purchase of $500 or more between 10 PM and 4 AM gets a review. The model scored it 0.046, which would have been an approval by itself. The card had been used at this merchant twice before, which helped keep the score down.",
          "queries": [
            {
              "name": "Score and reasons for this transaction",
              "rows": 1
            }
          ]
        },
        "What other transactions look like this one?": {
          "answer": "This customer made 2 other online purchases over $500, both at this merchant in December 2019. Neither was reported as fraud.",
          "queries": [
            {
              "name": "This customer's past transactions",
              "rows": 2
            }
          ]
        },
        "Who else has used this device?": {
          "answer": "Nobody else. This device has 47 purchases on it, all from this customer, going back to January 2019.",
          "queries": [
            {
              "name": "Transactions by device",
              "rows": 47
            }
          ]
        }
      }
    },
    {
      "transaction": {
        "transaction_id": "97a3e5c1046b4d2fb8f91c6d30e7a582",
        "transacted_at": "2020-12-19T22:51:55",
        "amount": 236.8,
        "merchant": "Bramble & Birch",
        "category": "misc_pos",
        "is_online": false,
        "distance_from_home_km": 17.6,
        "card_last4": "7712",
        "customer_id": "C0D9E35B8A6",
        "customer_name": "Curtis Yoder",
        "home_city": "Floyd",
        "home_state": "VA",
        "ip_address": null,
        "device_id": null
      },
      "result": {
        "decision": "approve",
        "model_decision": "approve",
        "model_available": true,
        "score": 0.021,
        "cutoffs": {
          "refer": 0.113,
          "decline": 0.96
        },
        "reasons": [
          {
            "source": "model",
            "code": "familiarity",
            "text": "The card was used at this merchant 3 times before"
          },
          {
            "source": "model",
            "code": "recent_spending",
            "text": "The card had already spent $42 in the past 24 hours and $310 in the past 7 days"
          },
          {
            "source": "model",
            "code": "distance",
            "text": "The merchant is about 18 km from the customer's home"
          }
        ]
      },
      "answers": {
        "Why was this approved?": {
          "answer": "The model scored it 0.021, below the 0.113 where reviews start, and no rules fired. The customer had been to this merchant 3 times before, it's about 18 km from home, and spending over the past week was modest.\n\nThe amount and the hour are both unusual for this customer, but they didn't push the score up enough for a review.",
          "queries": [
            {
              "name": "Score and reasons for this transaction",
              "rows": 1
            }
          ]
        },
        "What other transactions look like this one?": {
          "answer": "This customer made 3 earlier purchases at this merchant, from $38 to $71. None was reported as fraud.",
          "queries": [
            {
              "name": "This customer's past transactions",
              "rows": 3
            }
          ]
        }
      }
    },
    {
      "transaction": {
        "transaction_id": "e04d8b72c9364a1f85b7d6203fa19c5e",
        "transacted_at": "2020-12-16T08:04:33",
        "amount": 58.2,
        "merchant": "Copper Creek Fuel",
        "category": "gas_transport",
        "is_online": false,
        "distance_from_home_km": 9.4,
        "card_last4": "1653",
        "customer_id": "CE6027FD13B",
        "customer_name": "Joanna Whitfield",
        "home_city": "Cordova",
        "home_state": "AK",
        "ip_address": null,
        "device_id": null
      },
      "result": {
        "decision": "approve",
        "model_decision": "approve",
        "model_available": true,
        "score": 0.0004,
        "cutoffs": {
          "refer": 0.113,
          "decline": 0.96
        },
        "reasons": [
          {
            "source": "model",
            "code": "amount",
            "text": "Amount of $58.20 is close to this customer's normal"
          },
          {
            "source": "model",
            "code": "time",
            "text": "Purchase was made around 8 AM"
          },
          {
            "source": "model",
            "code": "familiarity",
            "text": "The card was used at this merchant 11 times before"
          }
        ]
      },
      "answers": {
        "Why was this approved?": {
          "answer": "Nothing about it stood out. The model scored it under 0.001 and no rules fired. The amount is close to this customer's normal, it was made around 8 AM, and the card had been used at this merchant 11 times before.",
          "queries": [
            {
              "name": "Score and reasons for this transaction",
              "rows": 1
            }
          ]
        },
        "What other transactions look like this one?": {
          "answer": "This customer made 11 earlier purchases at this merchant, from $44 to $66. None was reported as fraud.",
          "queries": [
            {
              "name": "This customer's past transactions",
              "rows": 11
            }
          ]
        }
      }
    },
    {
      "transaction": {
        "transaction_id": "18f6c2a95e7b4308bd41e97a6c05d3f7",
        "transacted_at": "2020-12-22T13:18:02",
        "amount": 21.45,
        "merchant": "Quillfeather Books",
        "category": "shopping_net",
        "is_online": true,
        "distance_from_home_km": null,
        "card_last4": "5908",
        "customer_id": "C482BF1D70E",
        "customer_name": "Andre Fontaine",
        "home_city": "Houlton",
        "home_state": "ME",
        "ip_address": "192.0.2.143",
        "device_id": "dev_1fa86c30d97b"
      },
      "result": {
        "decision": "approve",
        "model_decision": "approve",
        "model_available": true,
        "score": 0.038,
        "cutoffs": {
          "refer": 0.113,
          "decline": 0.96
        },
        "reasons": [
          {
            "source": "model",
            "code": "amount",
            "text": "Amount of $21.45 is well below this customer's normal"
          },
          {
            "source": "model",
            "code": "time",
            "text": "Purchase was made around 1 PM"
          },
          {
            "source": "model",
            "code": "pace",
            "text": "The card wasn't used in the past 24 hours"
          }
        ]
      },
      "answers": {
        "Why was this approved?": {
          "answer": "The model scored it 0.038, below the 0.113 where reviews start, and no rules fired. It's a small purchase in the middle of the day, and the card hadn't been used in the past 24 hours.",
          "queries": [
            {
              "name": "Score and reasons for this transaction",
              "rows": 1
            }
          ]
        },
        "What other transactions look like this one?": {
          "answer": "I found 212 online shopping purchases under $25 made in the afternoon over the past 90 days. 1 was later confirmed as fraud.",
          "queries": [
            {
              "name": "Similar transactions by type, amount, and time",
              "rows": 212
            }
          ]
        },
        "Who else has used this device?": {
          "answer": "I didn't find any other purchases from this device. This is the first time it shows up in the data.",
          "queries": [
            {
              "name": "Transactions by device",
              "rows": 0
            }
          ]
        }
      }
    }
  ],
  "picks": {
    "fraud": [
      "5b0c7e19d2a84f63b1e7a90c4d28f316",
      "c81f4a6720de4b95a3c60f7be915d248",
      "18f6c2a95e7b4308bd41e97a6c05d3f7"
    ],
    "tricky": [
      "2e96d0b3f7514c8892ad5e01c7b34f6a",
      "97a3e5c1046b4d2fb8f91c6d30e7a582"
    ]
  },
  "general": {
    "Which home cities have the most fraud?": {
      "answer": "In this sample, Bend, OR has the most with 12 fraud cases, then Salida, CO with 9 and Houlton, ME with 8. Those are counts, so cities with more customers will tend to rank higher.",
      "queries": [
        {
          "name": "Fraud totals by home city",
          "rows": 3
        }
      ]
    },
    "Is fraud higher on rainy days?": {
      "answer": "I can't look that up. The data doesn't include weather. I can compare fraud by day of the week, time of day, or home city instead.",
      "queries": []
    }
  },
  "fallback": {
    "answer": "The page is using samples, so only the suggested questions have answers. Your own questions will work once Claude is connected.",
    "queries": []
  }
};
